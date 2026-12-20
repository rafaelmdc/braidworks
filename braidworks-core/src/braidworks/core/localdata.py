"""One architecture for local data: declare, build, identify, check (#446).

A source with local data declares its datasets and implements one domain step,
``build(dataset, inputs, params, out, report)``. Core does everything else the same way
for every source: fetching inputs (downloads, or a source's API crawl written to a
canonical snapshot file), the consent gate, the build lock and atomic publish
(:func:`braidworks.core.localdb.ensure_local_db`), a standard metadata table written
into every artifact, two honest ids, status and verification.

Two ids:

- ``recipe_id``: how the data was made (source, dataset, release, the inputs' sha256,
  params, id version).
- ``content_id``: what it contains, hashed from the artifact's normalized rows at
  publish, so a snapshot and a local build match exactly when their data matches.

A run's fingerprint for a local backend is :func:`local_fingerprint` over the content
ids of the datasets that feed it. File stamps stay only as the in-session generation
guard (:class:`braidworks.core.source_identity.SourceBinding`).

Domain-neutral: nothing here knows what a taxon or a disease is.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import shutil
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata as _metadata
from pathlib import Path
from typing import Any, Protocol

from braidworks.core.capability import Parameter
from braidworks.core.exceptions import BackendConfigurationError
from braidworks.core.localdb import (
    ProgressCallback,
    _stderr_progress,
    default_db_path,
    download,
    ensure_local_db,
    fetch_remote_md5,
    md5_file,
)

logger = logging.getLogger(__name__)

INTERFACE_VERSION = 1
ID_VERSION = 1
META_TABLE = "braidworks_local_data"
ENTRY_POINT_GROUP = "braidworks.local_data"
_STATES = ("missing", "ready", "invalid")


# --- declarations ----------------------------------------------------------------------


@dataclass(frozen=True)
class DataInput:
    """One input a dataset is built from.

    ``file``: downloaded from ``url`` (or supplied by the user as a local file).
    ``crawl``: written by the source's ``fetch`` from an API, as a canonical file.
    """

    name: str
    kind: str = "file"
    url: str = ""
    description: str = ""
    # Set when upstream publishes ``<url>.md5`` (as NCBI does): downloads are checked
    # against it, and the URL is recorded for reference.
    checksum_url: str = ""
    # An input the user may supply (``--from name=FILE``); skipped when absent.
    optional: bool = False
    # A supplied file used where it is, not copied (multi-GB archives): the dataset
    # records its path and identity instead.
    reference: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "url": self.url,
            "description": self.description,
            "checksum_url": self.checksum_url,
            "optional": self.optional,
            "reference": self.reference,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> DataInput:
        return cls(
            data["name"],
            data.get("kind", "file"),
            data.get("url", ""),
            data.get("description", ""),
            data.get("checksum_url", ""),
            bool(data.get("optional", False)),
            bool(data.get("reference", False)),
        )


@dataclass(frozen=True)
class LocalDataset:
    """What a source's local dataset is, before anything is built."""

    source: str
    name: str
    description: str
    licence: str
    namespace: str
    filename: str  # may hold {param} placeholders, e.g. "pageviews-{month}.sqlite"
    inputs: tuple[DataInput, ...] = ()
    params: tuple[Parameter, ...] = ()
    backends: tuple[str, ...] = ("local",)
    size_bytes: int = 0
    download_bytes: int = 0
    licence_acceptance: bool = False
    # Tables whose rows change without the data changing (build logs, user review
    # history): left out of content_id. The metadata table is always left out.
    content_exclude: tuple[str, ...] = ()
    # Data that ships inside the package: ``filename`` is its absolute path, and
    # ``release`` names the version it ships.
    bundled: bool = False
    release: str = ""
    # "sqlite": metadata in a table inside the file. "file": any other file (a tree,
    # an archive); metadata in a sidecar ``<file>.braidworks.json``, content id from
    # the file's bytes.
    artifact: str = "sqlite"
    interface_version: int = INTERFACE_VERSION

    def to_json(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "name": self.name,
            "description": self.description,
            "licence": self.licence,
            "namespace": self.namespace,
            "filename": self.filename,
            "inputs": [i.to_json() for i in self.inputs],
            "params": [p.to_json() for p in self.params],
            "backends": list(self.backends),
            "size_bytes": self.size_bytes,
            "download_bytes": self.download_bytes,
            "licence_acceptance": self.licence_acceptance,
            "content_exclude": list(self.content_exclude),
            "bundled": self.bundled,
            "release": self.release,
            "artifact": self.artifact,
            "interface_version": self.interface_version,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> LocalDataset:
        return cls(
            source=data["source"],
            name=data["name"],
            description=data.get("description", ""),
            licence=data.get("licence", ""),
            namespace=data["namespace"],
            filename=data["filename"],
            inputs=tuple(DataInput.from_json(i) for i in data.get("inputs", [])),
            params=tuple(Parameter.from_json(p) for p in data.get("params", [])),
            backends=tuple(data.get("backends", ["local"])),
            size_bytes=int(data.get("size_bytes", 0)),
            download_bytes=int(data.get("download_bytes", 0)),
            licence_acceptance=bool(data.get("licence_acceptance", False)),
            content_exclude=tuple(data.get("content_exclude", [])),
            bundled=bool(data.get("bundled", False)),
            release=data.get("release", ""),
            artifact=data.get("artifact", "sqlite"),
            interface_version=int(data.get("interface_version", INTERFACE_VERSION)),
        )

    def effective_params(self, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        given = dict(params or {})
        unknown = set(given) - {p.name for p in self.params}
        if unknown:
            raise ValueError(
                f"{self.source}/{self.name}: unknown parameter(s) {sorted(unknown)}; "
                f"known: {[p.name for p in self.params] or 'none'}"
            )
        effective = {p.name: p.validate(given.get(p.name, p.default)) for p in self.params}
        for key, value in effective.items():
            text = str(value)
            if "/" in text or "\\" in text or ".." in text:
                raise ValueError(f"{self.source}/{self.name}: {key}={text!r} cannot hold a path")
        return effective

    def file_name(self, params: Mapping[str, Any] | None = None) -> str:
        return self.filename.format(**self.effective_params(params))

    def default_path(self, params: Mapping[str, Any] | None = None) -> Path:
        if self.bundled:
            return Path(self.filename)
        return default_db_path(self.namespace, self.file_name(params))

    def path_in(self, folder: Path | None, params: Mapping[str, Any] | None = None) -> Path:
        """Where this dataset lives: inside ``folder`` if given, else the default."""
        if folder is None:
            return self.default_path(params)
        return Path(folder) / self.file_name(params)


@dataclass(frozen=True)
class BuildInfo:
    """What a source's build reports back: the upstream release it built."""

    release: str
    details: dict[str, Any] = field(default_factory=dict)


class LocalDataSource(Protocol):
    """What a source with local data implements (found via ``braidworks.local_data``)."""

    def datasets(self) -> tuple[LocalDataset, ...]: ...

    def build(
        self,
        dataset: LocalDataset,
        inputs: dict[str, Path],
        params: dict[str, Any],
        out: Path,
        report: ProgressCallback,
    ) -> BuildInfo: ...

    # Optional: ``fetch(dataset, data_input, params, dest, report)`` for crawl inputs,
    # ``input_url(dataset, data_input, params) -> str`` when a download URL depends on
    # params beyond ``{param}`` placeholders, ``download(url, dest, report)`` when a
    # source must fetch its own files (custom headers),
    # ``check(dataset, connection) -> bool`` for extra validity checks, and
    # ``latest_release(dataset, client) -> LatestRelease``: the newest release upstream,
    # read cheaply (``braidworks.core.releases``).


@dataclass(frozen=True)
class DatasetStatus:
    """A dataset's state on this machine, as plain data (CLI, browser, MCP, R)."""

    source: str
    dataset: str
    state: str  # missing | ready | invalid
    path: Path
    detail: str = ""
    release: str = ""
    built_at: str = ""
    size_bytes: int = 0
    recipe_id: str = ""
    content_id: str = ""
    params: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "dataset": self.dataset,
            "state": self.state,
            "path": str(self.path),
            "detail": self.detail,
            "release": self.release,
            "built_at": self.built_at,
            "size_bytes": self.size_bytes,
            "recipe_id": self.recipe_id,
            "content_id": self.content_id,
            "params": dict(self.params),
        }


# --- ids -------------------------------------------------------------------------------


def canonical_json(value: Any) -> bytes:
    """Sorted-key, compact, UTF-8 JSON; refuses NaN and infinity (no stable form)."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# canonical_json's settings, kept as one encoder for the per-row hot loop.
_ROW_ENCODER = json.JSONEncoder(
    sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
)
_PLAIN_CELLS = (int, str, type(None))


def _cell(value: Any) -> Any:
    """A SQLite value in a form canonical JSON can hold without ambiguity."""
    if isinstance(value, bytes):
        return {"b": value.hex()}
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return {"f": repr(value)}
        return {"f": value.hex()}
    return value


def _content_tables(con: sqlite3.Connection, exclude: tuple[str, ...]) -> list[str]:
    rows = con.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'").fetchall()
    virtual = [name for name, sql in rows if sql and sql.upper().startswith("CREATE VIRTUAL")]
    skipped = {META_TABLE, *(e for e in exclude if "[" not in e)}
    return sorted(
        name
        for name, _ in rows
        if not name.startswith("sqlite_")
        and name not in skipped
        and name not in virtual
        and not any(name.startswith(f"{v}_") for v in virtual)  # FTS shadow tables
    )


def _row_exclusions(exclude: tuple[str, ...]) -> dict[str, set[str]]:
    """``"table[key]"`` entries: rows of ``table`` whose first column is ``key``."""
    out: dict[str, set[str]] = {}
    for entry in exclude:
        if "[" in entry and entry.endswith("]"):
            table, key = entry[:-1].split("[", 1)
            out.setdefault(table, set()).add(key)
    return out


def sqlite_content_id(path: Path, exclude: tuple[str, ...] = ()) -> str:
    """sha256 over every content table's rows in a fixed order, through a canonical
    encoding; excludes the metadata table and ``exclude``.

    One thread on purpose: reading tables ahead in threads was measured and gained
    nothing, because turning rows into Python values needs the interpreter lock (#547).
    """
    digest = hashlib.sha256(f"braidworks-content:{ID_VERSION}\n".encode())
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows_out = _row_exclusions(exclude)
        for table in _content_tables(con, exclude):
            columns = [row[1] for row in con.execute(f'PRAGMA table_info("{table}")')]
            select = ", ".join(f'"{c}"' for c in columns)
            # byte-exact and type-aware, whatever collation a column declares
            order = ", ".join(f'typeof("{c}"), "{c}" COLLATE BINARY' for c in columns)
            digest.update(canonical_json({"table": table, "columns": columns}) + b"\n")
            skip = rows_out.get(table, set())
            cursor = con.execute(f'SELECT {select} FROM "{table}" ORDER BY {order}')
            # The same bytes canonical_json gives each row, made faster (#452): plain
            # values skip _cell, one encoder is reused, and rows are hashed in blocks.
            while block := cursor.fetchmany(10_000):
                lines = []
                for row in block:
                    if skip and row[0] in skip:
                        continue  # a key/value row that varies without the data varying
                    lines.append(
                        _ROW_ENCODER.encode(
                            [v if type(v) in _PLAIN_CELLS else _cell(v) for v in row]
                        )
                    )
                if lines:
                    digest.update(("\n".join(lines) + "\n").encode("utf-8"))
    finally:
        con.close()
    return digest.hexdigest()


def recipe_id(
    dataset: LocalDataset, release: str, inputs: list[dict[str, Any]], params: dict[str, Any]
) -> str:
    recipe = {
        "id_version": ID_VERSION,
        "source": dataset.source,
        "dataset": dataset.name,
        "release": release,
        "inputs": sorted((i["name"], i["sha256"]) for i in inputs),
        "params": params,
    }
    return hashlib.sha256(canonical_json(recipe)).hexdigest()


def local_fingerprint(content_ids: Mapping[str, str]) -> str:
    """A local backend's fingerprint: its datasets' content ids, nothing about files."""
    payload = canonical_json(sorted(content_ids.items()))
    return "local:" + hashlib.sha256(payload).hexdigest()


# --- metadata --------------------------------------------------------------------------


def write_metadata(path: Path, meta: Mapping[str, Any]) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute(f"CREATE TABLE IF NOT EXISTS {META_TABLE} (key TEXT PRIMARY KEY, value TEXT)")
        con.executemany(
            f"INSERT OR REPLACE INTO {META_TABLE} (key, value) VALUES (?, ?)",
            [(key, json.dumps(value)) for key, value in meta.items()],
        )
        con.commit()
    finally:
        con.close()


def read_metadata_from(con: sqlite3.Connection) -> dict[str, Any] | None:
    try:
        rows = con.execute(f"SELECT key, value FROM {META_TABLE}").fetchall()
    except sqlite3.Error:
        return None
    return {key: json.loads(value) for key, value in rows}


def _is_sqlite(path: Path) -> bool:
    try:
        with Path(path).open("rb") as handle:
            return handle.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def sidecar_path(path: Path) -> Path:
    return Path(path).with_name(Path(path).name + ".braidworks.json")


def read_metadata(path: Path) -> dict[str, Any] | None:
    """The standard metadata of a built artifact, or ``None`` (missing or legacy)."""
    if not Path(path).is_file():
        return None
    sidecar = sidecar_path(path)
    if sidecar.is_file() and not _is_sqlite(path):
        try:
            return json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        return read_metadata_from(con)
    finally:
        con.close()


def is_current(path: Path) -> bool:
    """Built by this architecture, with an interface and id version this core reads."""
    meta = read_metadata(path)
    return bool(
        meta
        and meta.get("content_id")
        and meta.get("interface_version") == INTERFACE_VERSION
        and meta.get("id_version") == ID_VERSION
    )


def stamp(
    path: Path,
    dataset: LocalDataset,
    *,
    release: str,
    inputs: list[dict[str, Any]] | None = None,
    params: Mapping[str, Any] | None = None,
    licence_accepted: bool = False,
    builder_version: str = "",
) -> dict[str, Any]:
    """Compute the ids of a built SQLite artifact and write its metadata table.

    Builders call this through :func:`setup`; fixtures call it directly so small test
    databases are valid in the same way.
    """
    effective = dataset.effective_params(params)
    used = list(inputs or [])
    meta: dict[str, Any] = {
        "interface_version": INTERFACE_VERSION,
        "id_version": ID_VERSION,
        "source": dataset.source,
        "dataset": dataset.name,
        "release": release,
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "builder_version": builder_version,
        "inputs": used,
        "params": effective,
        "recipe_id": recipe_id(dataset, release, used, effective),
        "content_id": content_id_of(path, dataset),
    }
    if licence_accepted:
        meta["licence"] = dataset.licence
        meta["licence_accepted_at"] = meta["built_at"]
    if dataset.artifact == "file":
        sidecar_path(path).write_bytes(canonical_json(meta))
    else:
        write_metadata(path, meta)
    return meta


def content_id_of(path: Path, dataset: LocalDataset) -> str:
    """The content id: normalized rows for SQLite, the bytes for any other file."""
    if dataset.artifact == "file":
        return sha256_file(path)
    return sqlite_content_id(path, dataset.content_exclude)


# --- status, verify, setup -------------------------------------------------------------


def _find(source: LocalDataSource, name: str | None) -> LocalDataset:
    datasets = source.datasets()
    if name is None and len(datasets) == 1:
        return datasets[0]
    for dataset in datasets:
        if dataset.name == name:
            return dataset
    raise ValueError(f"no dataset {name!r}; datasets: {[d.name for d in datasets]}")


def input_address(
    source: LocalDataSource, dataset: LocalDataset, data_input: DataInput, params: dict[str, Any]
) -> str:
    """Where one file input is downloaded from; empty for a file the user supplies."""
    resolve = getattr(source, "input_url", None)
    if resolve:
        return resolve(dataset, data_input, params)
    return data_input.url.format(**params)


def setup_command(dataset: LocalDataset) -> str:
    return f"braidworks setup {dataset.source}" + (
        f" --dataset {dataset.name}" if dataset.name != dataset.source else ""
    )


def status_of(
    dataset: LocalDataset, path: Path, params: Mapping[str, Any] | None = None
) -> DatasetStatus:
    effective = dataset.effective_params(params)
    base = {"source": dataset.source, "dataset": dataset.name, "path": path, "params": effective}
    if dataset.bundled:
        if not path.is_file():
            return DatasetStatus(
                state="invalid", detail="the package's data file is missing", **base
            )
        return DatasetStatus(
            state="ready",
            detail="ships with the package",
            release=dataset.release,
            size_bytes=path.stat().st_size,
            content_id=sha256_file(path),
            **base,
        )
    if not path.exists():
        return DatasetStatus(state="missing", detail=f"run: {setup_command(dataset)}", **base)
    meta = read_metadata(path)
    if not meta or not is_current(path):
        return DatasetStatus(
            state="invalid",
            detail=(
                "built by an older Braidworks without the standard metadata; rebuild "
                f"with: {setup_command(dataset)} --refresh"
            ),
            size_bytes=path.stat().st_size,
            **base,
        )
    return DatasetStatus(
        state="ready",
        release=meta.get("release", ""),
        built_at=meta.get("built_at", ""),
        size_bytes=path.stat().st_size,
        recipe_id=meta.get("recipe_id", ""),
        content_id=meta.get("content_id", ""),
        **base,
    )


def status(
    source: LocalDataSource,
    name: str | None = None,
    *,
    params: Mapping[str, Any] | None = None,
    path: Path | None = None,
) -> DatasetStatus:
    dataset = _find(source, name)
    return status_of(dataset, dataset.path_in(Path(path) if path else None, params), params)


def verify(path: Path, dataset: LocalDataset) -> bool:
    """Re-hash the artifact and compare with its stored ``content_id``."""
    meta = read_metadata(path)
    if not meta or not meta.get("content_id"):
        return False
    return content_id_of(path, dataset) == meta["content_id"]


def setup(
    source: LocalDataSource,
    name: str | None = None,
    *,
    params: Mapping[str, Any] | None = None,
    path: Path | None = None,
    file: Path | None = None,
    refresh: bool = False,
    auto: bool = False,
    accept_licence: bool = False,
    files: Mapping[str, Path] | None = None,
    urls: Mapping[str, str] | None = None,
    progress: ProgressCallback | None = None,
    builder_version: str = "",
    accept_existing: bool = False,
    snapshot: str | None = None,
) -> DatasetStatus:
    """Make a dataset ready: fetch its inputs, build it, stamp it, publish atomically.

    ``path`` is a folder to build into (default: the data folder); ``file`` names the
    exact file instead (for callers that already chose one).
    ``files`` supplies local files for named inputs instead of downloading them;
    ``urls`` replaces a named input's download URL (a mirror). A ready dataset is
    reused only if it was built with the same params, files and URLs, unless
    ``accept_existing`` (any current build is reused; for callers that did not say).
    Acquisition needs consent (``auto`` or ``BRAIDWORKS_AUTO_DOWNLOAD``), and a licence
    that needs acceptance needs ``accept_licence`` (recorded with the data).
    ``snapshot`` (a folder, a Zenodo DOI or record link, or a manifest URL) installs a
    pre-built copy instead of building, accepted only if its rows hash to its content id.
    """
    dataset = _find(source, name)
    effective = dataset.effective_params(params)
    target = Path(file) if file else dataset.path_in(Path(path) if path else None, effective)
    report = progress or _stderr_progress()
    if dataset.bundled:
        return status_of(dataset, target, effective)
    if dataset.licence_acceptance and not accept_licence:
        current = status_of(dataset, target, effective)
        built_with = (read_metadata(target) or {}).get("params")
        if current.state != "ready" or refresh or built_with != effective:
            raise BackendConfigurationError(
                f"{dataset.source}/{dataset.name} is licensed {dataset.licence}, which you must "
                f"accept before downloading: {setup_command(dataset)} --accept-licence"
            )
    supplied = {k: Path(v) for k, v in (files or {}).items()}

    def build(tmp_target: Path) -> None:
        work = tmp_target.parent
        fetched: dict[str, Path] = {}
        records: list[dict[str, Any]] = []
        for data_input in dataset.inputs:
            if data_input.optional and data_input.name not in supplied:
                continue
            dest = work / f"input-{data_input.name}"
            if data_input.name in supplied and data_input.reference:
                dest = supplied[data_input.name].resolve()
                origin = f"file:{dest}"
            elif data_input.name in supplied:
                shutil.copyfile(supplied[data_input.name], dest)
                origin = f"file:{supplied[data_input.name].name}"
            elif data_input.kind == "crawl":
                fetch: Callable[..., None] | None = getattr(source, "fetch", None)
                if fetch is None:
                    raise BackendConfigurationError(
                        f"{dataset.source}: input {data_input.name!r} is a crawl but the source has no fetch()"
                    )
                fetch(dataset, data_input, effective, dest, report)
                origin = "crawl"
            else:
                url = (urls or {}).get(data_input.name)
                if url is None:
                    url = input_address(source, dataset, data_input, effective)
                fetch_file = getattr(source, "download", None)
                if fetch_file is not None:
                    fetch_file(url, dest, report)
                else:
                    download(url, dest, progress=progress, label=f"Downloading {data_input.name}")
                origin = url
            record = {
                "name": data_input.name,
                "kind": data_input.kind,
                "origin": origin,
                "size": dest.stat().st_size,
                "sha256": sha256_file(dest),
            }
            if data_input.checksum_url and data_input.name not in supplied:
                expected = fetch_remote_md5(origin)
                actual = md5_file(dest)
                if expected is not None and actual != expected:
                    raise BackendConfigurationError(
                        f"{dataset.source}: {data_input.name} checksum mismatch: expected "
                        f"{expected}, got {actual} (download corrupt?)"
                    )
                record["md5"] = actual
            fetched[data_input.name] = dest
            records.append(record)
        info = source.build(dataset, fetched, effective, tmp_target, report)
        stamp(
            tmp_target,
            dataset,
            release=info.release,
            inputs=records,
            params=effective,
            licence_accepted=accept_licence and dataset.licence_acceptance,
            builder_version=builder_version,
        )
        # Keep crawled inputs next to the artifact: they are the only record of what
        # an API returned, and what a snapshot (#450) will publish.
        crawls = [i.name for i in dataset.inputs if i.kind == "crawl" and i.name not in supplied]
        if crawls:
            keep = target.parent / f"{target.name}.inputs"
            keep.mkdir(parents=True, exist_ok=True)
            for name_ in crawls:
                shutil.copyfile(fetched[name_], keep / name_)

    if snapshot is not None:
        from braidworks.core import snapshot as snapshots

        entry, snapshot_files = snapshots.entry_for(snapshot, dataset, effective)

        def build(tmp_target: Path) -> None:
            snapshots.install(entry, snapshot_files, dataset, tmp_target, progress)

        def valid(candidate: Path) -> bool:
            meta = read_metadata(candidate) or {}
            return is_current(candidate) and meta.get("content_id") == entry["content_id"]

        return _publish(dataset, target, effective, valid, build, auto, refresh, progress)

    wanted_sha = {
        name: sha256_file(file)
        for name, file in supplied.items()
        if not any(i.name == name and i.reference for i in dataset.inputs)
    }

    def valid(candidate: Path) -> bool:
        if not is_current(candidate):
            return False
        if accept_existing:
            return True
        meta = read_metadata(candidate) or {}
        if meta.get("params", {}) != effective:
            return False
        recorded = {i.get("name"): i for i in meta.get("inputs", [])}
        for input_name, sha in wanted_sha.items():  # another file than the one built from
            if recorded.get(input_name, {}).get("sha256") != sha:
                return False
        for input_name, url in (urls or {}).items():  # another source than the one built from
            if recorded.get(input_name, {}).get("origin") != url:
                return False
        check = getattr(source, "check", None)
        if check is None or dataset.artifact != "sqlite":
            return True
        con = sqlite3.connect(f"file:{candidate}?mode=ro", uri=True)
        try:
            return bool(check(dataset, con))
        finally:
            con.close()

    return _publish(dataset, target, effective, valid, build, auto, refresh, progress)


def _publish(
    dataset: LocalDataset,
    target: Path,
    effective: dict[str, Any],
    valid: Callable[[Path], bool],
    build: Callable[[Path], None],
    auto: bool,
    refresh: bool,
    progress: ProgressCallback | None,
) -> DatasetStatus:
    ensure_local_db(
        target,
        is_valid=valid,
        build=build,
        consent_message=(
            f"{dataset.source}/{dataset.name} is not set up at {target}. Set it up with: "
            f"{setup_command(dataset)}"
        ),
        auto=auto,
        refresh=refresh,
        min_free_bytes=max(2 * dataset.size_bytes, 200_000_000),
        progress=progress,
    )
    return status_of(dataset, target, effective)


def bound_fingerprint(binding: Any, datasets: Mapping[str, str]) -> str:
    """A local backend's fingerprint, read inside its bound session.

    ``binding`` is the backend's :class:`~braidworks.core.source_identity.SourceBinding`
    over the artifact; ``datasets`` maps each dataset name it reads to the source id for
    the rebuild hint. The session keeps the file-stamp generation guard.
    """
    with binding.session() as con:
        meta = read_metadata_from(con) or {}
    if not meta.get("content_id"):
        source = next(iter(datasets.values()), "")
        raise BackendConfigurationError(
            f"local data has no content id; rebuild it with: braidworks setup {source} --refresh"
        )
    return local_fingerprint({name: meta["content_id"] for name in datasets})


# --- discovery -------------------------------------------------------------------------


def sources() -> dict[str, LocalDataSource]:
    """Every installed source with local data, by weaver id (``braidworks.local_data``)."""
    found: dict[str, LocalDataSource] = {}
    for ep in _metadata.entry_points(group=ENTRY_POINT_GROUP):
        try:
            found[ep.name] = ep.load()()
        except Exception:  # a broken plugin must not hide the others
            logger.warning("could not load local data for %s", ep.name, exc_info=True)
    return dict(sorted(found.items()))
