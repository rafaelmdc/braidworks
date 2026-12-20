"""Shared AGORA2 data access for agora_weaver.

Two data sources, joined at query time:

- **The bundled crosswalk** (``data/agora2_crosswalk.tsv``) — every AGORA2 strain's
  ``ncbi_taxid -> {reconstruction_id, gcf}`` (AGORA2 Supplementary Table S1). Ships in
  the package, so the ``core`` output group works offline for all 7,302 reconstructions.
- **The reaction DB** (a SQLite built by ``setup.ensure_agora_db``) — the per-model
  reaction repertoire and each reaction's subsystem/EC/KEGG/Rhea, all parsed from the
  AGORA2 SBML archive. Heavy, consent-gated; only needed for the ``reactions`` group.
"""

from __future__ import annotations

import codecs
import csv
import hashlib
import json
import logging
import re
import sqlite3
import uuid
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from types import MappingProxyType
from typing import Any

from braidworks.core.localdb import ensure_local_db
from braidworks.core.sqlite import readonly_uri

from agora_weaver.deflate64 import open_member

logger = logging.getLogger("agora_weaver.dataset")

# The bundled crosswalk's AGORA2 release — part of the (offline) fingerprint.
CROSSWALK_RELEASE = "AGORA2-v2.01"
_CROSSWALK_FILE = "agora2_crosswalk.tsv"


@lru_cache(maxsize=1)
def _crosswalk_index() -> Mapping[str, tuple[tuple[str, str], ...]]:
    """Immutable source index; callers receive detached projections."""
    raw = (files("agora_weaver") / "data" / _CROSSWALK_FILE).read_text(encoding="utf-8")
    table: dict[str, list[tuple[str, str]]] = {}
    for row in csv.DictReader(raw.splitlines(), delimiter="\t"):
        taxid = (row.get("ncbi_taxid") or "").strip()
        microbe_id = (row.get("microbe_id") or "").strip()
        if taxid and microbe_id:
            table.setdefault(taxid, []).append((microbe_id, (row.get("gcf") or "").strip()))
    return MappingProxyType({key: tuple(sorted(rows)) for key, rows in table.items()})


def crosswalk_taxids() -> frozenset[int]:
    """Exact taxids in the bundled release, not reaction/SBML availability.

    Derived from the same index as reconstruction lookups. Membership makes no
    ancestry/species inference and performs no acquisition. Integer values match
    core's canonical ``ncbi.taxon.id`` representation.
    """
    return frozenset(int(taxid) for taxid in _crosswalk_index())


def reconstructions_for(taxid: str) -> list[dict[str, str]]:
    """Detached, deterministically ordered reconstructions for one taxid."""
    return [
        {"reconstruction_id": rid, "gcf_id": gcf}
        for rid, gcf in _crosswalk_index().get(str(taxid).strip(), ())
    ]


@lru_cache(maxsize=1)
def _reconstruction_index() -> Mapping[str, tuple[tuple[str, str], ...]]:
    index: dict[str, set[tuple[str, str]]] = {}
    for taxid, rows in _crosswalk_index().items():
        for reconstruction_id, genome in rows:
            index.setdefault(reconstruction_id, set()).add((taxid, genome))
    return MappingProxyType({key: tuple(sorted(rows)) for key, rows in index.items()})


def reconstruction_for(reconstruction_id: str) -> list[dict[str, str]]:
    """All observed source taxid/genome associations for one reconstruction."""
    return [
        {"taxid": taxid, "reconstruction_id": reconstruction_id, "gcf_id": genome}
        for taxid, genome in _reconstruction_index().get(reconstruction_id, ())
    ]


@lru_cache(maxsize=1)
def _genome_index() -> Mapping[str, tuple[tuple[str, str], ...]]:
    index: dict[str, set[tuple[str, str]]] = {}
    for taxid, rows in _crosswalk_index().items():
        for reconstruction, genome in rows:
            if genome:
                index.setdefault(genome, set()).add((taxid, reconstruction))
    return MappingProxyType({key: tuple(sorted(rows)) for key, rows in index.items()})


def reconstructions_for_genome(genome: str) -> list[dict[str, str]]:
    """Exact observed versioned assembly identity; no GCA/GCF alias inference."""
    return [
        {"taxid": taxid, "reconstruction_id": rid, "gcf_id": genome}
        for taxid, rid in _genome_index().get(genome, ())
    ]


def load_crosswalk() -> dict[str, list[dict[str, str]]]:
    """Return a detached full crosswalk; single-taxid queries use the private index."""
    return {taxid: reconstructions_for(taxid) for taxid in _crosswalk_index()}


# --- Reaction DB (built by setup.ensure_agora_db) -------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reaction (reconstruction TEXT NOT NULL, abbreviation TEXT NOT NULL,
    PRIMARY KEY (reconstruction, abbreviation));
CREATE TABLE IF NOT EXISTS rxn_info (abbreviation TEXT PRIMARY KEY, subsystem TEXT,
    ec TEXT, kegg TEXT, rhea TEXT);
CREATE TABLE IF NOT EXISTS model_coverage (reconstruction TEXT PRIMARY KEY,
    status TEXT NOT NULL, reaction_count INTEGER NOT NULL, source_member TEXT NOT NULL,
    error TEXT);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def open_ro(db_path: str | Path) -> sqlite3.Connection:
    """Open the reaction DB read-only."""
    return sqlite3.connect(readonly_uri(db_path), uri=True)


def db_content_hash(db_path: str | Path) -> str | None:
    """The content hash recorded when the reaction DB was built, if readable."""
    try:
        con = open_ro(db_path)
    except sqlite3.Error:
        return None
    try:
        row = con.execute("SELECT value FROM meta WHERE key = 'content_hash'").fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None
    finally:
        con.close()


class IncompleteModelCoverage(ValueError):
    """The acquisition manifest cannot establish a model repertoire."""


def reactions_for(
    con: sqlite3.Connection, reconstruction_ids: Iterable[str]
) -> list[dict[str, Any]]:
    """The reaction repertoire of the given reconstruction(s), enriched + ordered.

    One row per (reconstruction, reaction): ``{reconstruction_id, abbreviation}`` plus
    whichever of ``subsystem/ec/kegg/rhea`` the VMH crosswalk has (empty fields omitted,
    not emitted as null). Ordered by (reconstruction_id, abbreviation).
    """
    out: list[dict[str, Any]] = []
    ids = sorted(set(reconstruction_ids))
    # Stay below SQLite's conservative parameter limit and bound intermediate rows.
    for start in range(0, len(ids), 250):
        chunk = ids[start : start + 250]
        placeholders = ",".join("?" for _ in chunk)
        coverage = {
            rid: (status, error)
            for rid, status, error in con.execute(
                f"SELECT reconstruction, status, error FROM model_coverage "
                f"WHERE reconstruction IN ({placeholders})",
                chunk,
            )
        }
        for rid in chunk:
            status, reason = coverage.get(rid, (None, "model not acquired"))
            if status != "processed":
                raise IncompleteModelCoverage(
                    f"reaction repertoire unavailable for {rid}: {reason}"
                )
        rows = con.execute(
            "SELECT r.reconstruction, r.abbreviation, i.subsystem, i.ec, i.kegg, i.rhea "
            "FROM reaction r LEFT JOIN rxn_info i ON i.abbreviation = r.abbreviation "
            f"WHERE r.reconstruction IN ({placeholders}) "
            "ORDER BY r.reconstruction, r.abbreviation",
            chunk,
        )
        for rid, abbrev, subsystem, ec, kegg, rhea in rows:
            rec: dict[str, Any] = {"reconstruction_id": rid, "abbreviation": abbrev}
            for key, val in (("subsystem", subsystem), ("ec", ec), ("kegg", kegg), ("rhea", rhea)):
                if val:
                    rec[key] = val
            out.append(rec)
    return out


# --- SBML parsing / build -------------------------------------------------------

# SBML reaction ids are prefixed 'R_'; the remainder is the VMH abbreviation.
# libSBML encodes non-alphanumerics as '__<ascii>__' (e.g. '(' -> '__40__'); decode
# back to the canonical VMH abbreviation so exchange/transport ids join the crosswalk.
_SBML_CODE = re.compile(r"__(\d+)__")


def _decode_sbml_id(sid: str) -> str:
    """Decode libSBML ``__<ascii>__`` escapes to the canonical VMH abbreviation."""
    return _SBML_CODE.sub(lambda m: chr(int(m.group(1))), sid)


class _Utf8:
    """An SBML byte stream read as text, one wrong byte at a time rather than all or
    nothing: the AGORA2 archive writes some drug names (``β``) in another encoding, and a
    strict reader would lose the whole model, E. coli K-12 among them."""

    def __init__(self, raw: Any) -> None:
        self._raw = raw
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")

    def read(self, size: int = -1) -> str:
        while data := self._raw.read(size):
            if text := self._decoder.decode(data):
                return text
        return self._decoder.decode(b"", final=True)


# One reaction's annotations: (subsystem, ec, kegg, rhea), each None when absent.
Annotations = tuple[str | None, str | None, str | None, str | None]
_RESOURCE = re.compile(r"identifiers\.org/(ec-code|kegg\.reaction|rhea)[/:](.+)$")
_FIELDS = ("subsystem", "ec-code", "kegg.reaction", "rhea")


def read_model(stream: Any) -> dict[str, Annotations]:
    """One SBML model's reactions, in order, each with the annotations the model gives it:
    its subsystem (the named group it belongs to), EC numbers, KEGG and Rhea ids.

    Reaction ids are VMH abbreviations (``R_`` stripped, SBML-decoded). Streams with
    ``iterparse`` and drops finished elements, so a model never fully materialises.
    """
    found: dict[str, dict[str, list[str]]] = {}
    parents: list[ET.Element] = []
    has_model = False
    reaction: dict[str, list[str]] | None = None
    group: str | None = None
    for event, elem in ET.iterparse(_Utf8(stream), events=("start", "end")):
        tag = elem.tag.rsplit("}", 1)[-1]
        if event == "start":
            if not parents and tag != "sbml":
                raise ET.ParseError("expected SBML root element")
            has_model = has_model or tag == "model"
            parents.append(elem)
            if tag == "reaction":
                rid = elem.get("id") or ""
                reaction = (
                    found.setdefault(_decode_sbml_id(rid[2:]), {}) if rid.startswith("R_") else None
                )
            elif tag == "group":
                group = (_attribute(elem, "name") or "").strip() or None
            elif tag == "li" and reaction is not None:
                if match := _RESOURCE.search(_attribute(elem, "resource") or ""):
                    _add(reaction, match[1], match[2])
            elif tag == "member" and group:
                member = _decode_sbml_id((_attribute(elem, "idRef") or "").removeprefix("R_"))
                if member in found:
                    _add(found[member], "subsystem", group)
            continue
        if tag == "reaction":
            reaction = None
        elif tag == "group":
            group = None
        parents.pop()
        if parents:
            parents[-1].remove(elem)
        elem.clear()
    if not has_model:
        raise ET.ParseError("SBML model element missing")
    return {
        rid: tuple(", ".join(values[f]) if values.get(f) else None for f in _FIELDS)
        for rid, values in found.items()
    }


def _attribute(elem: ET.Element, name: str) -> str | None:
    """An attribute by its local name: SBML's packages and RDF put theirs in namespaces."""
    return next((v for k, v in elem.attrib.items() if k.rsplit("}", 1)[-1] == name), None)


def _add(values: dict[str, list[str]], field: str, value: str) -> None:
    if (value := value.strip()) and value not in values.setdefault(field, []):
        values[field].append(value)


def iter_sbml_reactions(sbml_bytes_or_stream: Any) -> Iterator[str]:
    """Yield the VMH reaction abbreviations of one SBML stream."""
    yield from read_model(sbml_bytes_or_stream)


class _Consensus:
    """Reaction annotations gathered over every model: for each field, the value most
    models give (the first in alphabetical order on a tie), so no single model decides."""

    def __init__(self) -> None:
        self._votes: dict[str, tuple[Counter, Counter, Counter, Counter]] = {}

    def add(self, reactions: Mapping[str, Annotations]) -> None:
        for rid, values in reactions.items():
            votes = self._votes.setdefault(rid, (Counter(), Counter(), Counter(), Counter()))
            for counter, value in zip(votes, values, strict=True):
                if value is not None:
                    counter[value] += 1

    def rows(self) -> Iterator[tuple[str, str | None, str | None, str | None, str | None]]:
        for rid, votes in sorted(self._votes.items()):
            yield (rid, *(min(v, key=lambda x: (-v[x], x)) if v else None for v in votes))


def _build_reaction_db(
    sbml_zip: str | Path,
    rxn_info: Iterable[tuple[str, str | None, str | None, str | None, str | None]] | None,
    db_path: str | Path,
    *,
    content_hash: str,
    annotation_source: str | None = None,
    sbml_source: str | None = None,
) -> int:
    """Build the reaction SQLite from the AGORA2 SBML zip.

    Streams every ``*.xml`` model in ``sbml_zip``, recording (reconstruction, reaction)
    membership. Reaction annotations come from the models, unless ``rxn_info`` supplies
    ``(abbreviation, subsystem, ec, kegg, rhea)`` rows.
    Returns the number of membership rows written.
    """
    if not content_hash.strip():
        raise ValueError("AGORA reaction build requires a nonempty source content hash")
    annotation_digest = hashlib.sha256()
    annotation_count = 0

    def annotated_rows(rows):
        nonlocal annotation_count
        for row in rows:
            annotation_digest.update(json.dumps(row, separators=(",", ":")).encode())
            annotation_digest.update(b"\n")
            annotation_count += 1
            yield row

    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    try:
        con.executescript(_SCHEMA)
        consensus = _Consensus()
        written = 0
        skipped = 0
        processed = 0
        with zipfile.ZipFile(sbml_zip) as zf:
            for name in zf.namelist():
                if not name.endswith(".xml"):
                    continue
                reconstruction = Path(name).stem
                try:
                    with open_member(zf, name) as fh:
                        # Materialize per model so a malformed one is skipped, not fatal — a
                        # multi-thousand-model archive can carry the odd corrupt SBML file.
                        reactions = read_model(fh)
                        rows = [(reconstruction, abbrev) for abbrev in reactions]
                except ET.ParseError as exc:
                    logger.warning("skipping malformed SBML model %s: %s", name, exc)
                    skipped += 1
                    con.execute(
                        "INSERT INTO model_coverage VALUES (?, ?, ?, ?, ?)",
                        (reconstruction, "skipped", 0, name, str(exc)),
                    )
                    continue
                processed += 1
                if rxn_info is None:
                    consensus.add(reactions)
                con.execute(
                    "INSERT INTO model_coverage VALUES (?, ?, ?, ?, ?)",
                    (reconstruction, "processed", len(set(rows)), name, None),
                )
                cur = con.executemany(
                    "INSERT OR IGNORE INTO reaction (reconstruction, abbreviation) VALUES (?, ?)",
                    rows,
                )
                written += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        con.executemany(
            "INSERT OR REPLACE INTO rxn_info (abbreviation, subsystem, ec, kegg, rhea) "
            "VALUES (?, ?, ?, ?, ?)",
            annotated_rows(consensus.rows() if rxn_info is None else rxn_info),
        )
        if written == 0:
            raise ValueError("no reactions parsed from the AGORA2 SBML archive")
        if skipped:
            logger.warning("skipped %d malformed SBML model(s) of the archive", skipped)
        con.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('content_hash', ?)",
            (content_hash,),
        )
        con.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('release', ?)",
            (CROSSWALK_RELEASE,),
        )
        con.executemany(
            "INSERT OR REPLACE INTO meta VALUES (?, ?)",
            [
                ("schema_version", "2"),
                ("models_processed", str(processed)),
                ("models_skipped", str(skipped)),
                ("build_id", uuid.uuid4().hex),
                ("annotation_sha256", annotation_digest.hexdigest()),
                ("annotation_rows", str(annotation_count)),
                (
                    "annotation_source",
                    annotation_source
                    or ("the SBML models" if rxn_info is None else "caller-supplied"),
                ),
                ("sbml_source", sbml_source or str(sbml_zip)),
                ("annotation_hash_encoding", "ordered-json-rows-v1"),
            ],
        )
        con.commit()
        return written
    finally:
        con.close()


def reaction_db_is_valid(path: Path) -> bool:
    """Validate the complete reaction query schema and source identity."""
    try:
        con = open_ro(path)
    except sqlite3.Error:
        return False
    try:
        con.execute("SELECT reconstruction, abbreviation FROM reaction LIMIT 0")
        con.execute("SELECT abbreviation, subsystem, ec, kegg, rhea FROM rxn_info LIMIT 0")
        con.execute(
            "SELECT reconstruction, status, reaction_count, source_member, error "
            "FROM model_coverage LIMIT 0"
        )
        metadata = dict(con.execute("SELECT key, value FROM meta"))
        return (
            bool(metadata.get("content_hash"))
            and con.execute("SELECT 1 FROM reaction LIMIT 1").fetchone() is not None
            and con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        )
    except sqlite3.Error:
        return False
    finally:
        con.close()


def build_reaction_db(
    sbml_zip: str | Path,
    rxn_info: Iterable[tuple[str, str | None, str | None, str | None, str | None]] | None,
    db_path: str | Path,
    *,
    content_hash: str,
    annotation_source: str | None = None,
    sbml_source: str | None = None,
    stamp: bool = True,
) -> int:
    """Stage, validate and publish a complete replacement, preserving targets on failure.

    Records the archive identity and digest/count/source of the ingested annotation
    rows. Missing source URLs are explicitly identified as caller-supplied/local.
    """
    written = 0

    def build(staged: Path) -> None:
        nonlocal written
        written = _build_reaction_db(
            sbml_zip,
            rxn_info,
            staged,
            content_hash=content_hash,
            annotation_source=annotation_source,
            sbml_source=sbml_source,
        )
        if stamp:  # a valid local dataset on its own (setup() stamps with its inputs)
            from braidworks.core.localdata import stamp as stamp_dataset

            from .local_data import REACTIONS

            stamp_dataset(staged, REACTIONS, release=CROSSWALK_RELEASE)

    ensure_local_db(
        Path(db_path),
        is_valid=reaction_db_is_valid,
        build=build,
        consent_message="",
        auto=True,
        refresh=True,
        min_free_bytes=0,
    )
    return written
