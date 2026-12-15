"""A run as an RO-Crate: the export files plus ``ro-crate-metadata.json`` (#443).

The crate follows RO-Crate 1.3 and the Process Run Crate 0.6 profile: one
``CreateAction`` for the run, Braidworks and each source package as its tools, each
source's data as a ``Dataset`` with its version, licence and citation, and the
export files as its results. Identifiers in the files are written as CURIEs.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections import Counter
from collections.abc import Collection
from datetime import UTC, datetime
from importlib import metadata
from typing import TYPE_CHECKING, Any

from braidworks.core.excel_output import PARTS, braidworks_version, export_files
from braidworks.core.licenses import is_known_license
from braidworks.core.references import used_sources

if TYPE_CHECKING:
    from braidworks._result import Result

RO_CRATE = "https://w3id.org/ro/crate/1.3"
PROCESS_RUN_CRATE = "https://w3id.org/ro/wfrun/process/0.6"
METADATA = "ro-crate-metadata.json"
# Where the docs say that each source's data keeps its provider's licence.
LICENSES_PAGE = (
    "https://rafaelmdc.github.io/braidworks/explanation/where-data-comes-from/"
    "#licences-and-citation"
)
WEAVER_ENTRY_POINTS = "braidworks.weavers"
_DOI = re.compile(r"10\.\d{4,9}/[^\s\"'<>\]]+[^\s.,;:)\]\"'<>]")
# Licences that are not SPDX identifiers get a local entity instead of an SPDX link.
_NOT_SPDX = {"Public Domain", "Open"}

_FILE_KINDS = {
    ".csv": ("text/csv", "Results table"),
    ".tsv": ("text/tab-separated-values", "Results table"),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "Results workbook",
    ),
    ".bib": ("application/x-bibtex", "Citations (BibTeX)"),
}
_FILE_DESCRIPTIONS = {
    "Results table": "One row per input, with identifiers written as CURIEs.",
    "Results workbook": "Results and Sources sheets, with identifiers written as CURIEs.",
    "Sources": "When the run ran, the route it took, each source's version and the references.",
    "Citations (BibTeX)": "BibTeX entries for every source that answered, and for Braidworks.",
}


def _one(values: list[dict[str, str]]) -> dict[str, str] | list[dict[str, str]]:
    """RO-Crate prefers a single value to a one-item list."""
    return values[0] if len(values) == 1 else values


def _iso(timestamp: str) -> str:
    """ISO 8601 with a numeric offset (``+00:00``), the form validators accept."""
    return timestamp[:-1] + "+00:00" if timestamp.endswith("Z") else timestamp


def _ref(entity_id: str) -> dict[str, str]:
    return {"@id": entity_id}


def _slug(*parts: str) -> str:
    """A local id from ``parts``; ``~`` joins them and is never inside a part."""
    return "~".join(re.sub(r"[^A-Za-z0-9._-]+", "-", p).strip("-") or "x" for p in parts)


def _file_entity(name: str, data: bytes) -> dict[str, Any]:
    kind = next((k for suffix, k in _FILE_KINDS.items() if name.endswith(suffix)), None)
    encoding, title = kind or ("application/octet-stream", name)
    if ".sources." in name:
        title = "Sources"
    return {
        "@id": name,
        "@type": "File",
        "name": title,
        "description": _FILE_DESCRIPTIONS.get(title, title),
        "encodingFormat": encoding,
        "contentSize": str(len(data)),
    }


def _package_versions() -> dict[str, tuple[str, str]]:
    """Each installed source's ``weaver_id -> (distribution, version)``."""
    found = {}
    for ep in metadata.entry_points(group=WEAVER_ENTRY_POINTS):
        if ep.dist is not None:
            found[ep.name] = (ep.dist.name, ep.dist.version)
    return found


def _software(name: str, version: str) -> dict[str, Any]:
    known = version not in ("", "unknown")
    return {
        "@id": f"https://pypi.org/project/{name}/{version}/"
        if known
        else f"#software-{_slug(name)}",
        "@type": "SoftwareApplication",
        "name": name,
        "version": version,
        "url": f"https://pypi.org/project/{name}/",
    }


# A licence named in words: the standard page for it, where there is one.
_LICENSE_PAGES = {"Public Domain": "https://creativecommons.org/publicdomain/mark/1.0/"}


def _license_entity(license_id: str) -> dict[str, Any]:
    if license_id in _LICENSE_PAGES:
        return {
            "@id": _LICENSE_PAGES[license_id],
            "@type": "CreativeWork",
            "name": license_id,
            "description": "Public Domain Mark: the work is free of known copyright.",
        }
    if is_known_license(license_id) and license_id not in _NOT_SPDX:
        return {
            "@id": f"https://spdx.org/licenses/{license_id}",
            "@type": "CreativeWork",
            "name": license_id,
            "description": f"The {license_id} licence (SPDX identifier {license_id}).",
        }
    return {
        "@id": f"#license-{_slug(license_id)}",
        "@type": "CreativeWork",
        "name": license_id,
        "description": f"Licence as the source states it: {license_id}.",
    }


def _citation_entity(weaver_id: str, citation: str) -> dict[str, Any]:
    doi = _DOI.search(citation)
    if doi:
        return {
            "@id": f"https://doi.org/{doi.group(0)}",
            "@type": "ScholarlyArticle",
            "name": "Publication to cite",
        }
    return {"@id": f"#citation-{_slug(weaver_id)}", "@type": "CreativeWork", "name": citation}


def _source_description(result: Result, used: Any) -> str:
    """How many rows this source answered through this backend, and why it fell back."""
    rows, why = 0, Counter()
    for record in result._records:
        steps = [
            s
            for s in record.get("completion", [])
            if (s.get("weaver_id") or "") == used.weaver_id
            and s.get("backend") == used.backend
            and s.get("fingerprint") == used.fingerprint
            and s.get("status") != "skipped"
        ]
        if steps:
            rows += 1
            why.update(s["fallback"] for s in steps if s.get("fallback"))
    text = (
        f"{used.weaver_id} data, read through its {used.backend} backend for "
        f"{rows} row{'s' if rows != 1 else ''}."
    )
    if why:
        text += (
            " Fell back here because: "
            + "; ".join(f"{r} ({n})" for r, n in why.most_common())
            + "."
        )
    return text


def crate_metadata(result: Result, files: dict[str, bytes]) -> dict[str, Any]:
    """The ``ro-crate-metadata.json`` document describing ``result`` and ``files``."""
    raw = result.raw
    have = sorted({t for braid in result.route for t in braid.from_types})
    want = list(result.want)
    asked = f"{', '.join(have) or 'inputs'} -> {', '.join(want)}"
    published = _iso(raw.finished_at or datetime.now(UTC).isoformat(timespec="seconds"))
    entities: dict[str, dict[str, Any]] = {}

    def add(entity: dict[str, Any]) -> dict[str, str]:
        entities.setdefault(entity["@id"], entity)
        return _ref(entity["@id"])

    parts = [add(_file_entity(name, data)) for name, data in sorted(files.items())]

    tools = [add(_software("braidworks-core", braidworks_version()))]
    seen_tools = {tools[0]["@id"]}
    packages = _package_versions()
    references = {ref.weaver_id: ref for ref in raw.references}
    sources = []
    for used in used_sources(raw, result.route):
        if used.weaver_id in packages:
            tool = add(_software(*packages[used.weaver_id]))
            if tool["@id"] not in seen_tools:
                seen_tools.add(tool["@id"])
                tools.append(tool)
        ref = references.get(used.weaver_id)
        source: dict[str, Any] = {
            "@id": "#source-"
            + _slug(used.weaver_id, used.backend, used.fingerprint or "not-recorded"),
            "@type": "Dataset",
            "name": used.weaver_id,
            "description": _source_description(result, used),
            "version": used.fingerprint or "not recorded",
        }
        if ref is not None:
            if ref.source_url:
                source["url"] = ref.source_url
            if ref.license:
                source["license"] = add(_license_entity(ref.license))
            if ref.citation:
                source["citation"] = add(_citation_entity(used.weaver_id, ref.citation))
        sources.append(add(source))

    query = [
        add({"@id": "#have", "@type": "PropertyValue", "name": "have", "value": ", ".join(have)}),
        add({"@id": "#want", "@type": "PropertyValue", "name": "want", "value": ", ".join(want)}),
    ]
    for name, value in sorted((result.parameters or {}).items()):
        query.append(
            add(
                {
                    "@id": f"#parameter-{_slug(name)}",
                    "@type": "PropertyValue",
                    "name": name,
                    "value": json.dumps(value, sort_keys=True),
                }
            )
        )

    inputs = len(result.rows)
    action: dict[str, Any] = {
        "@id": f"#run-{_slug(result.run_id or 'run')}",
        "@type": "CreateAction",
        "name": f"Braidworks run: {asked}",
        "description": (
            f"Looked up {inputs} input{'s' if inputs != 1 else ''} ({asked}) through "
            f"{len(sources)} source{'s' if len(sources) != 1 else ''}."
        ),
        "instrument": _one(tools),
        "object": _one(query + sources),
        "result": _one(parts),
        "actionStatus": (
            "http://schema.org/FailedActionStatus"
            if result.rows and all(row.get("status") == "error" for row in result.rows)
            else "http://schema.org/CompletedActionStatus"
        ),
    }
    if raw.started_at:
        action["startTime"] = _iso(raw.started_at)
    if raw.finished_at:
        action["endTime"] = _iso(raw.finished_at)
    add(action)

    root = {
        "@id": "./",
        "@type": "Dataset",
        "name": f"Braidworks run: {asked}",
        "description": (
            "Results of a Braidworks run, with the sources it read, their versions, "
            "licences and citations."
        ),
        "datePublished": published,
        "license": add(
            {
                "@id": LICENSES_PAGE,
                "@type": "CreativeWork",
                "name": "Each source's licence",
                "description": (
                    "The data in this crate comes from the sources listed in it; each "
                    "source's own licence (its license property) applies to its data."
                ),
            }
        ),
        "conformsTo": _ref(PROCESS_RUN_CRATE),
        "hasPart": _one(parts),
        "mentions": _ref(action["@id"]),
    }
    profile = {
        "@id": PROCESS_RUN_CRATE,
        "@type": ["CreativeWork", "Profile"],
        "name": "Process Run Crate",
        "version": "0.6",
    }
    descriptor = {
        "@id": METADATA,
        "@type": "CreativeWork",
        "conformsTo": _ref(RO_CRATE),
        "about": _ref("./"),
    }
    return {
        "@context": f"{RO_CRATE}/context",
        "@graph": [descriptor, root, profile, *entities.values()],
    }


def crate_files(
    result: Result, *, include: Collection[str] = PARTS, fmt: str = "csv"
) -> dict[str, bytes]:
    """The crate's files by name: the export parts (with CURIEs) and the metadata."""
    files = export_files(result, f"results.{fmt}", include=include, fmt=fmt, curies=True)
    document = crate_metadata(result, files)
    files[METADATA] = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")
    return files


def crate_zip(result: Result, *, include: Collection[str] = PARTS, fmt: str = "csv") -> bytes:
    """The crate as one ``.zip``, metadata at its root."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, data in sorted(crate_files(result, include=include, fmt=fmt).items()):
            bundle.writestr(name, data)
    return buffer.getvalue()
