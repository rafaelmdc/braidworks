"""The local backend for gtdb_weaver — the authoritative NCBI→GTDB crosswalk.

Serves lookups from a small SQLite crosswalk (``taxonomy.build_crosswalk_db``)
built from GTDB metadata (bac120 + ar53). Dispatches on whichever input strand is
present: an NCBI taxid (authoritative) or a GTDB species name. Not configured until
the crosswalk DB exists on disk — the introspection builder points it at the default
path without building, so the manifest is complete while goldens skip until a DB is
wired (the fixture builder wires the bundled fixture crosswalk).

Two capabilities:
  - ``describe_gtdb_taxonomy`` — GTDB id + lineage from the crosswalk.
  - ``describe_gtdb_tree_placement`` — the organism's ``gtdb.tree.rootpath`` on the
    GTDB reference tree, for consumers computing patristic distance. Needs the tree
    files too; without them these queries simply miss (the crosswalk lookups still work).

Guide: weaverkit/docs/implementing-backends.md
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from braidworks.core import (
    BackendBase,
    BackendConfigurationError,
    Candidate,
    LookupRecord,
    MatchStatus,
    ResolverRecord,
)
from braidworks.core.source_identity import SourceBinding

from gtdb_weaver import taxonomy, tree
from gtdb_weaver.releases import file_hash

_TREE_PLACEMENT = "describe_gtdb_tree_placement"


class GtdbLocalBackend(BackendBase):
    """local backend — NCBI-taxid / species-name -> GTDB via the crosswalk SQLite."""

    name = "local"

    def __init__(
        self,
        db_path: str | Path | None = None,
        tree_paths: list[str | Path] | None = None,
    ) -> None:
        # ``None`` means "the default DB path, present-or-not" (introspection form).
        self._db_path = Path(db_path) if db_path is not None else _default_db_path()
        self._tree_paths = [Path(p) for p in (tree_paths or [])]
        self._source = SourceBinding(
            self._db_path,
            lambda con: dict(con.execute("SELECT key, value FROM meta")),
            components=tuple(self._tree_paths),
        )
        self._rootpaths: tree._RootPathIndex | None = None  # lazy, cached per instance
        self._tree_ids: dict[str, str] | None = None

    def is_configured(self) -> bool:
        return self._db_path.exists() and self._db_path.stat().st_size > 0

    def fingerprint(self) -> str:
        """The crosswalk's content id and each wired tree's bytes (#446)."""
        if not self.is_configured():
            return "gtdb-local-none"
        from braidworks.core.exceptions import BackendConfigurationError
        from braidworks.core.localdata import local_fingerprint, read_metadata_from, sha256_file

        with self._source.session() as con:  # keeps the generation guard
            meta = read_metadata_from(con) or {}
        if not meta.get("content_id"):
            raise BackendConfigurationError(
                "local data has no content id; rebuild it with: braidworks setup gtdb --refresh"
            )
        if self._tree_ids is None:
            self._tree_ids = {f"tree:{p.name}": sha256_file(p) for p in self._tree_paths}
        return local_fingerprint({"crosswalk": meta["content_id"], **self._tree_ids})

    def _reference_rootpaths(self, con: Any) -> tree._RootPathIndex:
        """Leaf-accession → root path for the wired reference tree(s); {} if none present."""
        if self._rootpaths is None:
            row = con.execute("SELECT value FROM meta WHERE key='source_bundle'").fetchone()
            if row:
                bundle = json.loads(row[0])
                if bundle.get("kind") == "official-release":
                    expected = {
                        r["md5"]
                        for label, r in bundle["resources"].items()
                        if label.endswith("_tree")
                    }
                    if any(
                        not path.exists() or file_hash(path, "md5") not in expected
                        for path in self._tree_paths
                    ):
                        raise BackendConfigurationError(
                            "GTDB trees do not match the crosswalk release/checksum bundle"
                        )
            texts = (p.read_text(encoding="utf-8") for p in self._tree_paths if p.exists())
            self._rootpaths = tree.load_rootpath_index(texts)
        return self._rootpaths

    async def fetch(
        self,
        capability_id: str,
        queries: list[dict[str, Any]],
        *,
        requested_outputs: frozenset[str],
        groups_to_compute: frozenset[str],
        params: dict[str, Any] | None = None,
    ) -> list[LookupRecord]:
        if "representative" in groups_to_compute:
            return await asyncio.to_thread(self._fetch_sync, capability_id, queries, True)
        return await asyncio.to_thread(self._fetch_sync, capability_id, queries)

    def _fetch_sync(
        self, capability_id: str, queries: list[dict[str, Any]], representative: bool = False
    ) -> list[LookupRecord]:
        with self._source.session() as con:
            if capability_id == _TREE_PLACEMENT:
                return self._fetch_tree_placement(con, queries)
            return self._fetch_taxonomy(con, queries, representative)

    def _fetch_taxonomy(
        self, con: Any, queries: list[dict[str, Any]], representative: bool = False
    ) -> list[LookupRecord | ResolverRecord]:
        def values_for(gtdb_taxonomy: str) -> dict[str, Any] | None:
            taxon_id, lineage = taxonomy.parse_gtdb_taxonomy(gtdb_taxonomy)
            if taxon_id is None:
                return None
            values: dict[str, Any] = {"gtdb.taxon.id": taxon_id, "gtdb.lineage": lineage}
            if representative:
                release_row = con.execute("SELECT value FROM meta WHERE key='release'").fetchone()
                accession = taxonomy.rep_accession(con, gtdb_taxonomy)
                values["gtdb.genome.representative"] = {
                    "gtdb_taxon_id": taxon_id,
                    "source_accession": accession,
                    "release": release_row[0] if release_row else None,
                    "relation": "representative of the resolved GTDB species, not necessarily the input strain",
                    "source": "local crosswalk",
                    "available": accession is not None,
                }
            return values

        # one record per query, in order — never reorder/drop
        return [_record(query, taxonomy.classify(con, query), values_for) for query in queries]

    def _fetch_tree_placement(
        self, con: Any, queries: list[dict[str, Any]]
    ) -> list[LookupRecord | ResolverRecord]:
        rootpaths = self._reference_rootpaths(con)

        def values_for(gtdb_taxonomy: str) -> dict[str, Any] | None:
            accession = taxonomy.rep_accession(con, gtdb_taxonomy)
            path = rootpaths.path_for(accession) if accession else None
            # None: the species has no representative leaf in the wired tree(s)
            return {"gtdb.tree.rootpath": [list(step) for step in path]} if path else None

        return [_record(query, taxonomy.classify(con, query), values_for) for query in queries]


def _record(
    query: dict[str, Any],
    classification: taxonomy.Classification,
    values_for: Any,
) -> LookupRecord | ResolverRecord:
    """One query's record: the answer, a miss, or every GTDB species for review.

    See ``taxonomy.MAJORITY_SHARE`` for when genomes classified in several GTDB species
    still give one answer. Otherwise each species is a candidate, scored by its share of
    the genomes; a species with nothing to offer here (no tree leaf) is not a candidate.
    """
    if classification.ambiguous:
        candidates = [
            Candidate(values=values, score=classification.share(count))
            for gtdb_taxonomy, count in classification.counts
            if (values := values_for(gtdb_taxonomy))
        ]
        if candidates:
            return ResolverRecord(
                query=query,
                status=MatchStatus.AMBIGUOUS,
                requires_review=True,
                candidates=candidates,
            )
        return LookupRecord(query=query, found=False)
    values = values_for(classification.taxonomy) if classification.taxonomy else None
    if not values:
        return LookupRecord(query=query, found=False)  # a miss is normal
    warning = classification.stray_warning()
    return LookupRecord(
        query=query, found=True, values=values, warnings=(warning,) if warning else ()
    )


def _default_db_path() -> Path:
    """Per-user default crosswalk DB path (matches ``setup.default_db_path``)."""
    from gtdb_weaver.setup import default_db_path

    return default_db_path()
