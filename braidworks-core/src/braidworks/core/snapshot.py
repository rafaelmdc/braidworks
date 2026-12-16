"""Pre-built, dated snapshots of local data (#450).

A snapshot is a folder (or a Zenodo record) holding each built artifact, gzipped, and a
``braidworks-snapshot.json`` manifest with its checksum and ids. ``braidworks setup
<source> --snapshot <doi|url|folder>`` downloads it instead of building, and accepts it
only if the checksum matches and the rows hash to the recorded content id, so a snapshot
gives the same answers as a local build of the same data.

Only data whose licence allows republishing is packed (see
:func:`braidworks.core.licenses.allows_redistribution`).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import shutil
import urllib.parse
import urllib.request
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from braidworks.core.exceptions import BackendConfigurationError
from braidworks.core.licenses import allows_redistribution
from braidworks.core.localdata import (
    LocalDataset,
    canonical_json,
    content_id_of,
    is_current,
    read_metadata,
    sidecar_path,
    verify,
)
from braidworks.core.localdb import DOWNLOAD_TIMEOUT_SECONDS, USER_AGENT, download

MANIFEST = "braidworks-snapshot.json"
SNAPSHOT_VERSION = 1

_ZENODO_DOI = re.compile(
    r"^(?:doi:|https?://(?:dx\.)?doi\.org/)?10\.5281/zenodo\.(\d+)$", re.IGNORECASE
)
_ZENODO_RECORD = re.compile(r"^https?://(sandbox\.)?zenodo\.org/records?/(\d+)/?$", re.IGNORECASE)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --- packing ---------------------------------------------------------------------------


def pack(entries: Iterable[tuple[LocalDataset, Path]], out: Path) -> dict[str, Any]:
    """Write each built artifact, gzipped, and the manifest into ``out``.

    Refuses data whose licence does not allow republishing, and any artifact that is not
    a current, intact build (its rows must still hash to its content id).
    """
    out = Path(out)
    datasets: list[dict[str, Any]] = []
    for dataset, path in entries:
        where = f"{dataset.source}/{dataset.name}"
        if not allows_redistribution(dataset.licence):
            raise BackendConfigurationError(
                f"{where} is licensed {dataset.licence!r}, which does not clearly allow "
                "redistribution; it can only be built from the original source"
            )
        path = Path(path)
        if not is_current(path) or not verify(path, dataset):
            raise BackendConfigurationError(
                f"{where} at {path} is not a current, intact build; set it up again first"
            )
        meta = read_metadata(path) or {}
        out.mkdir(parents=True, exist_ok=True)
        packed = out / f"{path.name}.gz"
        # mtime=0 and no file name: the same build packs to the same bytes
        with (
            path.open("rb") as raw,
            packed.open("wb") as dest,
            gzip.GzipFile(filename="", mode="wb", fileobj=dest, mtime=0, compresslevel=6) as zipped,
        ):
            shutil.copyfileobj(raw, zipped, 1024 * 1024)
        datasets.append(
            {
                "source": dataset.source,
                "dataset": dataset.name,
                "release": meta.get("release", ""),
                "params": meta.get("params", {}),
                "licence": dataset.licence,
                "artifact": dataset.artifact,
                "content_id": meta["content_id"],
                "recipe_id": meta.get("recipe_id", ""),
                "file": packed.name,
                "sha256": sha256_of(packed),
                "size": packed.stat().st_size,
                "unpacked_size": path.stat().st_size,
                "metadata": meta,
            }
        )
    manifest = {
        "snapshot_version": SNAPSHOT_VERSION,
        "datasets": sorted(datasets, key=lambda d: (d["source"], d["dataset"], d["file"])),
    }
    (out / MANIFEST).write_bytes(canonical_json(manifest))
    return manifest


# --- locating and installing -------------------------------------------------------------


def _get_json(url: str) -> Any:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
        return json.load(response)


def locate(ref: str) -> dict[str, str]:
    """The snapshot's files, by name, as local paths or URLs.

    ``ref`` is a folder (or its manifest), a Zenodo DOI or record link, or the URL of a
    manifest (its files sit next to it).
    """
    local = Path(ref).expanduser()
    if local.exists():
        folder = local if local.is_dir() else local.parent
        return {p.name: str(p) for p in sorted(folder.iterdir()) if p.is_file()}
    doi, record = _ZENODO_DOI.match(ref.strip()), _ZENODO_RECORD.match(ref.strip())
    if doi or record:
        host = "sandbox.zenodo.org" if record and record.group(1) else "zenodo.org"
        record_id = doi.group(1) if doi else record.group(2)
        data = _get_json(f"https://{host}/api/records/{record_id}")
        return {f["key"]: f["links"]["self"] for f in data.get("files", [])}
    if ref.startswith(("https://", "http://")) and ref.endswith(MANIFEST):
        manifest = _get_json(ref)
        files = {MANIFEST: ref}
        for entry in manifest.get("datasets", []):
            files[entry["file"]] = urllib.parse.urljoin(ref, entry["file"])
        return files
    raise BackendConfigurationError(
        f"cannot find a snapshot at {ref!r}: give a folder, a Zenodo DOI or record link "
        f"(10.5281/zenodo.N), or the URL of a {MANIFEST}"
    )


def _read_manifest(files: Mapping[str, str]) -> dict[str, Any]:
    if MANIFEST not in files:
        raise BackendConfigurationError(f"the snapshot has no {MANIFEST}")
    where = files[MANIFEST]
    if where.startswith(("https://", "http://")):
        return _get_json(where)
    return json.loads(Path(where).read_text(encoding="utf-8"))


def entry_for(
    ref: str, dataset: LocalDataset, params: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, str]]:
    """The manifest entry for ``dataset`` built with ``params``, and the snapshot's files."""
    files = locate(ref)
    manifest = _read_manifest(files)
    if manifest.get("snapshot_version") != SNAPSHOT_VERSION:
        raise BackendConfigurationError(
            f"the snapshot at {ref} has format {manifest.get('snapshot_version')!r}; "
            f"this Braidworks reads format {SNAPSHOT_VERSION}"
        )
    offered = [
        d
        for d in manifest.get("datasets", [])
        if d.get("source") == dataset.source and d.get("dataset") == dataset.name
    ]
    for entry in offered:
        if entry.get("params", {}) == dict(params):
            return entry, files
    held = [f"{d['source']}/{d['dataset']} {d.get('params', {})}" for d in manifest["datasets"]]
    raise BackendConfigurationError(
        f"the snapshot at {ref} has no {dataset.source}/{dataset.name} with params "
        f"{dict(params)}; it holds: {held}"
    )


def install(
    entry: Mapping[str, Any],
    files: Mapping[str, str],
    dataset: LocalDataset,
    target: Path,
    progress: Any = None,
) -> None:
    """Fetch the packed artifact into ``target`` and check it is exactly what was packed.

    Called inside ``setup``'s lock with a temporary ``target``; a failure publishes
    nothing.
    """
    where = f"{dataset.source}/{dataset.name}"
    name = entry["file"]
    if name not in files:
        raise BackendConfigurationError(f"the snapshot lists {name} but does not hold it")
    packed = target.with_name(target.name + ".gz")
    origin = files[name]
    if origin.startswith(("https://", "http://")):
        download(origin, packed, progress=progress, label=f"Downloading {name}")
    else:
        shutil.copyfile(origin, packed)
    if sha256_of(packed) != entry["sha256"]:
        raise BackendConfigurationError(
            f"{where}: the snapshot file {name} does not match its checksum (download corrupt?)"
        )
    with gzip.open(packed, "rb") as zipped, target.open("wb") as dest:
        shutil.copyfileobj(zipped, dest, 1024 * 1024)
    packed.unlink()
    if dataset.artifact == "file":
        sidecar_path(target).write_bytes(canonical_json(entry["metadata"]))
    meta = read_metadata(target) or {}
    if (
        not is_current(target)
        or (meta.get("source"), meta.get("dataset")) != (dataset.source, dataset.name)
        or meta.get("content_id") != entry["content_id"]
        or content_id_of(target, dataset) != entry["content_id"]
    ):
        raise BackendConfigurationError(
            f"{where}: the snapshot's data does not hash to its recorded content id, or was "
            "made by an incompatible Braidworks version; it was not installed"
        )
