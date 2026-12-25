"""The weaver spec: the contract an agent fills in *before* writing any code.

A ``weaver.spec.toml`` declares what a weaver is — its source, license, identity,
the capabilities it offers (each consuming **registered shared keys** and grouping
its outputs), the backends it ships, and golden examples. ``load_spec`` parses it
with the stdlib ``tomllib`` (no dependency); ``validate_spec`` returns a list of
human-readable problems (empty == valid). The scaffold generator and conformance
checks both read this, so the spec is the single source of truth a weaver is built
*and verified* against.

See ``weaverkit/README.md`` for why this is TOML rather than YAML.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from braidworks.core import TypeStandard
from braidworks.core.request_policy import RequestPolicy

from weaverkit.keys import (
    IDENTIFIER_ENDINGS,
    KEY_STANDARDS,
    OUTPUT_KEYS,
    SHARED_KEYS,
    KeyStandard,
    is_shared_key,
)

_DB_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_KEY_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")


class SpecError(Exception):
    """A spec file is malformed at the structural level (cannot even be loaded).

    Value-level problems (an unregistered consume key, overlapping groups, …) are
    *not* exceptions — they come back from ``validate_spec`` as a list of strings,
    so an agent can see every problem at once instead of one-at-a-time.
    """


@dataclass(frozen=True)
class GroupSpec:
    """One output group: a set of outputs computed together (maps to OutputGroup)."""

    id: str
    outputs: tuple[str, ...]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GroupSpec:
        try:
            return cls(id=str(data["id"]), outputs=tuple(data["outputs"]))
        except KeyError as exc:
            raise SpecError(f"output group missing required key: {exc}") from None
        except TypeError as exc:
            raise SpecError(f"output group 'outputs' must be a list: {exc}") from None


PARAM_TYPES = ("string", "int", "float", "bool")


@dataclass(frozen=True)
class ParameterSpec:
    """One declared per-query parameter (maps to core ``Parameter``).

    A knob the caller may pass at run time (a filter, sort, page size, threshold) —
    distinct from the input strands. ``type`` is one of :data:`PARAM_TYPES`; ``enum``
    (optional) restricts the accepted values; ``default`` (optional) is used when the
    caller omits it.
    """

    name: str
    type: str = "string"
    enum: tuple[Any, ...] = ()
    default: Any = None
    description: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ParameterSpec:
        try:
            return cls(
                name=str(data["name"]),
                type=str(data.get("type", "string")),
                enum=tuple(data.get("enum", ())),
                default=data.get("default"),
                description=str(data.get("description", "")),
            )
        except KeyError as exc:
            raise SpecError(f"parameter missing required key: {exc}") from None
        except TypeError as exc:
            raise SpecError(f"parameter 'enum' must be a list: {exc}") from None


@dataclass(frozen=True)
class CapabilitySpec:
    """One declared operation: consumes shared keys, produces grouped outputs."""

    id: str
    consumes: tuple[str, ...]
    groups: tuple[GroupSpec, ...]
    backends: tuple[str, ...] = ()
    max_batch_size: int | None = None
    # Ids per request for this capability, when its endpoint differs from the backend's
    # [backend.<name>] chunk_size (a paginated list, a per-id lookup). Checked by verify.
    chunk_size: int | None = None
    cost: float = 1.0
    # Group ids the backend *always* computes internally, even when the caller asked
    # for none of their outputs (e.g. a resolver always resolves the name -> id
    # "core" before it can fetch lineage). These are unioned into the mapper's
    # ``computed_groups`` (the cache key) so it isn't under-reported.
    always_computed_groups: tuple[str, ...] = ()
    # Produced join keys that are intrinsically one→many (cardinality fan-out): the
    # weaver emits a *list* and the executor may fork one child per value (per
    # ExpandPolicy). Must be a subset of ``produces``. Maps to Capability.set_outputs.
    set_outputs: tuple[str, ...] = ()
    # When true, ``consumes`` is a set of *alternatives* (any one input suffices) rather
    # than a conjunction (all required). Maps to Capability.consumes_any: the planner then
    # offers an edge from each alternative input to each produced type.
    consumes_any: bool = False
    # Per-query knobs the capability accepts (maps to Capability.parameters).
    parameters: tuple[ParameterSpec, ...] = ()
    # Capped lists -> the produced count holding their true size (Capability.totals).
    totals: dict[str, str] = field(default_factory=dict)
    # Produced outputs that are lists; they read back as a Listing (Capability.lists).
    lists: tuple[str, ...] = ()

    @property
    def produces(self) -> tuple[str, ...]:
        """Union of every group's outputs (what the capability emits externally)."""
        seen: list[str] = []
        for g in self.groups:
            for o in g.outputs:
                if o not in seen:
                    seen.append(o)
        return tuple(seen)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CapabilitySpec:
        try:
            return cls(
                id=str(data["id"]),
                consumes=tuple(data["consumes"]),
                groups=tuple(GroupSpec.from_dict(g) for g in data.get("group", ())),
                backends=tuple(data.get("backends", ())),
                max_batch_size=data.get("max_batch_size"),
                chunk_size=data.get("chunk_size"),
                cost=float(data.get("cost", 1.0)),
                always_computed_groups=tuple(data.get("always_computed_groups", ())),
                set_outputs=tuple(data.get("set_outputs", ())),
                consumes_any=bool(data.get("consumes_any", False)),
                parameters=tuple(ParameterSpec.from_dict(p) for p in data.get("parameter", ())),
                totals={str(k): str(v) for k, v in data.get("totals", {}).items()},
                lists=tuple(str(x) for x in data.get("lists", ())),
            )
        except KeyError as exc:
            raise SpecError(f"capability missing required key: {exc}") from None
        except TypeError as exc:
            raise SpecError(f"capability has a wrong-typed field: {exc}") from None


@dataclass(frozen=True)
class GoldenSpec:
    """A known input→output example, used by the conformance golden runner."""

    capability: str
    input: dict[str, Any]
    expect: dict[str, Any]
    # a negative control: the source must answer no match for this input (#456)
    miss: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GoldenSpec:
        miss = bool(data.get("miss", False))
        if miss and data.get("expect"):
            raise SpecError("a golden with miss = true expects no match: drop its expect")
        if not miss and "expect" not in data:
            raise SpecError("golden example missing required key: 'expect'")
        try:
            return cls(
                capability=str(data["capability"]),
                input=dict(data["input"]),
                expect=dict(data.get("expect") or {}),
                miss=miss,
            )
        except KeyError as exc:
            raise SpecError(f"golden example missing required key: {exc}") from None
        except TypeError as exc:
            raise SpecError(f"golden 'input'/'expect' must be tables: {exc}") from None


@dataclass(frozen=True)
class RetiredSpec:
    """``[[retired]]``: a source, or some of its backends, shut down for good (#461).
    Routes then leave it out and ``braidworks doctor`` says when and why."""

    since: str
    reason: str
    backends: tuple[str, ...] = ()  # empty: the whole source
    replacement: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RetiredSpec:
        return cls(
            since=str(data.get("since", "")),
            reason=str(data.get("reason", "")).strip(),
            backends=tuple(str(b) for b in data.get("backends", ())),
            replacement=str(data.get("replacement", "")),
        )


def validate_retired(retired: RetiredSpec, backends: tuple[str, ...]) -> list[str]:
    problems = []
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", retired.since):
        problems.append(f"[[retired]] since {retired.since!r} must be a date, YYYY-MM-DD")
    if not retired.reason:
        problems.append("[[retired]] needs a reason, which doctor shows to users")
    problems += [
        f"[[retired]] names backend {name!r}, which the spec does not declare"
        for name in retired.backends
        if name not in backends
    ]
    return problems


_WATCH_KEYS = ("backend", "version_url", "version_header", "openapi_url")


@dataclass(frozen=True)
class WatchSpec:
    """What else a provider publishes for the upstream watch (#456): a version endpoint
    or release header, and an OpenAPI definition. Read by ``weaverkit watch``."""

    backend: str = "api"
    version_url: str = ""
    version_header: str = ""
    openapi_urls: tuple[str, ...] = ()  # one or more OpenAPI definitions, merged
    unknown: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WatchSpec:
        return cls(
            backend=str(data.get("backend", "api")),
            version_url=str(data.get("version_url", "")),
            version_header=str(data.get("version_header", "")),
            openapi_urls=_urls(data.get("openapi_url", ())),
            unknown=tuple(sorted(str(k) for k in data if k not in _WATCH_KEYS)),
        )


def _urls(value: Any) -> tuple[str, ...]:
    """``openapi_url`` as written: one URL, or a list of them (a provider with one
    definition per service, as UniProt)."""
    if isinstance(value, str):
        return (value,) if value else ()
    return tuple(str(v) for v in value)


def validate_watch(watch: WatchSpec, backends: set[str]) -> list[str]:
    """Problems with a ``[watch]`` table."""
    problems = [f"[watch] has unknown key {key!r}" for key in watch.unknown]
    if watch.backend not in backends:
        problems.append(
            f"[watch] backend {watch.backend!r} has no [backend.{watch.backend}] request policy"
        )
    for name, url in [("version_url", watch.version_url)] + [
        ("openapi_url", u) for u in watch.openapi_urls
    ]:
        if url and not url.startswith("https://"):
            problems.append(f"[watch] {name} must be an https:// URL")
    return problems


@dataclass(frozen=True)
class BulkSpec:
    """A bulk-file source: one backend builds a large local DB from a download.

    Its presence triggers generation of ``setup.py`` (``ensure_<db>_db``) and an
    ``ensure`` CLI so the multi-GB artifact is fetched into the user cache on first
    use rather than committed.
    """

    backend: str
    archive_url: str
    filename: str

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, db_name: str) -> BulkSpec:
        try:
            return cls(
                backend=str(data["backend"]),
                archive_url=str(data["archive_url"]),
                filename=str(data.get("filename", f"{db_name}.sqlite")),
            )
        except KeyError as exc:
            raise SpecError(f"[bulk] missing required key: {exc}") from None


LOCAL_INPUT_KINDS = ("file", "crawl")
LOCAL_ARTIFACTS = ("sqlite", "file")


@dataclass(frozen=True)
class LocalInputSpec:
    """One input a local dataset is built from (``[[local_data.input]]``)."""

    name: str
    kind: str = "file"
    url: str = ""
    checksum_url: str = ""
    optional: bool = False
    reference: bool = False
    description: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LocalInputSpec:
        try:
            return cls(
                name=str(data["name"]),
                kind=str(data.get("kind", "file")),
                url=str(data.get("url", "")),
                checksum_url=str(data.get("checksum_url", "")),
                optional=bool(data.get("optional", False)),
                reference=bool(data.get("reference", False)),
                description=str(data.get("description", "")),
            )
        except KeyError as exc:
            raise SpecError(f"[[local_data.input]] missing required key: {exc}") from None


@dataclass(frozen=True)
class LocalDataSpec:
    """A dataset the source's local backend reads (``[[local_data]]``, #449).

    Mirrors :class:`braidworks.core.localdata.LocalDataset`: the scaffold writes it into
    ``local_data.py`` and ``braidworks setup`` builds it.
    """

    name: str
    filename: str
    description: str = ""
    licence: str = ""
    namespace: str = ""
    artifact: str = "sqlite"
    backends: tuple[str, ...] = ("local",)
    size_bytes: int = 0
    download_bytes: int = 0
    licence_acceptance: bool = False
    content_exclude: tuple[str, ...] = ()
    inputs: tuple[LocalInputSpec, ...] = ()
    params: tuple[ParameterSpec, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LocalDataSpec:
        try:
            return cls(
                name=str(data["name"]),
                filename=str(data["filename"]),
                description=str(data.get("description", "")),
                licence=str(data.get("licence", "")),
                namespace=str(data.get("namespace", "")),
                artifact=str(data.get("artifact", "sqlite")),
                backends=tuple(data.get("backends", ("local",))),
                size_bytes=int(data.get("size_bytes", 0)),
                download_bytes=int(data.get("download_bytes", 0)),
                licence_acceptance=bool(data.get("licence_acceptance", False)),
                content_exclude=tuple(data.get("content_exclude", ())),
                inputs=tuple(LocalInputSpec.from_dict(i) for i in data.get("input", ())),
                params=tuple(ParameterSpec.from_dict(p) for p in data.get("parameter", ())),
            )
        except KeyError as exc:
            raise SpecError(f"[[local_data]] missing required key: {exc}") from None

    def to_dataset(self, spec: WeaverSpec) -> Any:
        """The core declaration this section describes."""
        from braidworks.core.capability import Parameter
        from braidworks.core.localdata import DataInput, LocalDataset

        return LocalDataset(
            source=spec.resolved_weaver_id,
            name=self.name,
            description=self.description,
            licence=self.licence or spec.license,
            namespace=self.namespace or spec.db_name,
            filename=self.filename,
            inputs=tuple(
                DataInput(
                    i.name,
                    kind=i.kind,
                    url=i.url,
                    description=i.description,
                    checksum_url=i.checksum_url,
                    optional=i.optional,
                    reference=i.reference,
                )
                for i in self.inputs
            ),
            params=tuple(
                Parameter(p.name, p.type, enum=p.enum, default=p.default, description=p.description)
                for p in self.params
            ),
            backends=self.backends,
            size_bytes=self.size_bytes,
            download_bytes=self.download_bytes,
            licence_acceptance=self.licence_acceptance,
            content_exclude=self.content_exclude,
            artifact=self.artifact,
        )


@dataclass(frozen=True)
class WeaverSpec:
    """The whole contract for one weaver, loaded from ``weaver.spec.toml``."""

    db_name: str
    title: str
    version: str
    license: str
    source_url: str
    fingerprint_source: str
    source_sample: str
    backends: tuple[str, ...]
    capabilities: tuple[CapabilitySpec, ...]
    weaver_id: str = ""
    kind: str = "lookup"
    api_key: str = "none"
    # Structured provenance for automatic references (issue #1). ``license`` should be
    # a known identifier (ideally SPDX, e.g. ``CC-BY-4.0`` / ``CC0-1.0``); ``citation``
    # is the DOI or reference text; ``attribution`` names the provider to credit. These
    # flow into the runtime WeaverManifest.provenance so a braid can cite its sources.
    citation: str = ""
    attribution: str = ""
    # One BibTeX entry for the paper ``citation`` names, keyed by the weaver id (#439).
    bibtex: str = ""
    bulk: BulkSpec | None = None
    local_data: tuple[LocalDataSpec, ...] = ()
    # ``[backend.<name>]``: how each API backend's provider wants to be asked (#550);
    # the keys are core RequestPolicy fields. Kept raw so validate_spec can report.
    backend_policies: dict[str, dict] = field(default_factory=dict)
    golden: tuple[GoldenSpec, ...] = field(default_factory=tuple)
    watch: WatchSpec | None = None
    retired: tuple[RetiredSpec, ...] = ()
    # Optional ``[types]`` table: per-weaver descriptions that override the key
    # registry for types this weaver consumes or produces.
    type_overrides: dict[str, str] = field(default_factory=dict)
    # Optional ``[keys]`` table: new shared keys this weaver introduces, with their
    # descriptions. A consumed key must be registered in ``weaverkit.keys`` or declared
    # here, so a weaver built outside this repository can bring its own join keys.
    new_keys: dict[str, str] = field(default_factory=dict)
    # The identifier standard a ``[keys]`` entry declares in its inline-table form
    # (``{ description, prefix, category }``, ``{ description, text = true }`` or
    # ``{ description, reason }``). Absent for the plain-string form.
    new_key_standards: dict[str, KeyStandard] = field(default_factory=dict)

    @property
    def package(self) -> str:
        """The Python package / workspace member name, e.g. ``madin_weaver``."""
        return f"{self.db_name}_weaver"

    @property
    def distribution(self) -> str:
        """The name on PyPI, e.g. ``braidworks-madin``. The import name stays ``package``."""
        return "braidworks-" + self.db_name.replace("_", "-")

    @property
    def resolved_weaver_id(self) -> str:
        """Manifest ``weaver_id`` — explicit if set, else the db name."""
        return self.weaver_id or self.db_name

    def request_policies(self) -> dict[str, RequestPolicy]:
        """Each declared backend's core RequestPolicy (raises ValueError if invalid)."""
        return {
            name: RequestPolicy.from_json(table)
            for name, table in sorted(self.backend_policies.items())
        }

    def local_data_specs(self) -> tuple[LocalDataSpec, ...]:
        """``[[local_data]]``, or the one dataset ``[bulk]`` stands for."""
        if self.local_data:
            return self.local_data
        if self.bulk is not None:
            return (
                LocalDataSpec(
                    name=self.db_name,
                    filename=self.bulk.filename,
                    backends=(self.bulk.backend,),
                    inputs=(LocalInputSpec("archive", url=self.bulk.archive_url),),
                ),
            )
        return ()

    def local_datasets(self) -> tuple[Any, ...]:
        """The core ``LocalDataset`` declarations for this spec."""
        return tuple(d.to_dataset(self) for d in self.local_data_specs())

    def capability(self, capability_id: str) -> CapabilitySpec | None:
        for c in self.capabilities:
            if c.id == capability_id:
                return c
        return None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WeaverSpec:
        weaver = data.get("weaver", data)
        bulk_data = data.get("bulk")
        try:
            db_name = str(weaver["db_name"])
            bulk = BulkSpec.from_dict(bulk_data, db_name=db_name) if bulk_data else None
            return cls(
                db_name=db_name,
                title=str(weaver["title"]),
                version=str(weaver["version"]),
                license=str(weaver["license"]),
                source_url=str(weaver["source_url"]),
                fingerprint_source=str(weaver["fingerprint_source"]),
                source_sample=str(weaver["source_sample"]),
                backends=tuple(weaver["backends"]),
                weaver_id=str(weaver.get("weaver_id", "")),
                kind=str(weaver.get("kind", "lookup")),
                api_key=str(weaver.get("api_key", "none")),
                citation=str(weaver.get("citation", "")),
                attribution=str(weaver.get("attribution", "")),
                bibtex=str(weaver.get("bibtex", "")).strip(),
                bulk=bulk,
                local_data=tuple(LocalDataSpec.from_dict(d) for d in data.get("local_data", ())),
                backend_policies={
                    str(name): table if isinstance(table, dict) else {"": table}
                    for name, table in data.get("backend", {}).items()
                },
                capabilities=tuple(CapabilitySpec.from_dict(c) for c in data.get("capability", ())),
                golden=tuple(GoldenSpec.from_dict(g) for g in data.get("golden", ())),
                watch=WatchSpec.from_dict(data["watch"]) if "watch" in data else None,
                retired=tuple(RetiredSpec.from_dict(r) for r in data.get("retired", ())),
                type_overrides={str(k): str(v) for k, v in data.get("types", {}).items()},
                new_keys={
                    str(k): str(v.get("description", "") if isinstance(v, dict) else v)
                    for k, v in data.get("keys", {}).items()
                },
                new_key_standards={
                    str(k): standard
                    for k, v in data.get("keys", {}).items()
                    if (standard := _declared_standard(v)) is not None
                },
            )
        except KeyError as exc:
            raise SpecError(f"spec missing required key: {exc}") from None
        except TypeError as exc:
            raise SpecError(f"spec has a wrong-typed field: {exc}") from None


def _spec_types(spec: WeaverSpec) -> set[str]:
    """Every type the spec's capabilities consume or produce."""
    return {t for cap in spec.capabilities for t in (*cap.consumes, *cap.produces)}


def _declared_standard(value: Any) -> KeyStandard | None:
    """The standard a ``[keys]`` inline table declares, if any."""
    if not isinstance(value, dict):
        return None
    prefix, reason = str(value.get("prefix", "")), str(value.get("reason", ""))
    category = str(value.get("category", ""))
    if value.get("text"):
        return KeyStandard("text", prefix, category, reason)
    if not (prefix or reason or category):
        return None
    return KeyStandard("identifier", prefix, category, reason)


def type_standards(spec: WeaverSpec) -> dict[str, TypeStandard]:
    """Each used type's identifier standard: the spec's ``[keys]`` declaration for keys
    it introduces, else weaverkit's key table. Plain values are omitted."""
    standards = {}
    for type_id in sorted(_spec_types(spec)):
        declared = spec.new_key_standards.get(type_id) or KEY_STANDARDS.get(type_id)
        standard = declared.as_type_standard() if declared is not None else None
        if standard is not None:
            standards[type_id] = standard
    return standards


def type_descriptions(spec: WeaverSpec) -> dict[str, str]:
    """One-line meaning of each consumed/produced type, sorted by type id.

    The spec's ``[types]`` table wins; otherwise the key registry (``SHARED_KEYS`` for
    join keys, ``OUTPUT_KEYS`` for outputs) supplies the text. Types with no
    description anywhere are omitted (see :func:`undescribed_types`).
    """
    described = {}
    for type_id in sorted(_spec_types(spec)):
        override = spec.type_overrides.get(type_id, "").strip()
        declared = spec.new_keys.get(type_id, "").strip()
        text = override or declared or SHARED_KEYS.get(type_id) or OUTPUT_KEYS.get(type_id) or ""
        if text.strip():
            described[type_id] = text.strip()
    return described


def undescribed_types(spec: WeaverSpec) -> list[str]:
    """Types the spec uses that have no description in ``[types]`` or the registry."""
    return sorted(_spec_types(spec) - set(type_descriptions(spec)))


def load_spec(path: str | Path) -> WeaverSpec:
    """Parse a ``weaver.spec.toml`` into a :class:`WeaverSpec`.

    Raises :class:`SpecError` if the file is missing or not parseable. Returns a
    spec object that may still be *invalid* — call :func:`validate_spec` on it.
    """
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SpecError(f"cannot read spec at {path}: {exc}") from None
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise SpecError(f"{path} is not valid TOML: {exc}") from None
    return WeaverSpec.from_dict(data)


_BIBTEX_HEAD = re.compile(r"\s*@(\w+)\s*\{\s*([^,\s{}]+)\s*,")
_BIBTEX_DOI = re.compile(r"\bdoi\s*=\s*[{\"]\s*([^}\"]+?)\s*[}\"]", re.IGNORECASE)
_CITATION_DOI = re.compile(r"(?:doi\.org/|doi:\s*)(10\.\S+)", re.IGNORECASE)


def _bibtex_entry(text: str) -> tuple[str, str] | None:
    """``(type, key)`` when ``text`` is exactly one balanced BibTeX entry, else None."""
    head = _BIBTEX_HEAD.match(text)
    if not head:
        return None
    depth = 0
    start = text.index("{", head.start())
    for index in range(start, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return (head.group(1), head.group(2)) if not text[index + 1 :].strip() else None
    return None


def bibtex_problems(spec: WeaverSpec) -> list[str]:
    """Errors in ``[weaver].bibtex``: one entry, keyed by the weaver id, the citation's DOI."""
    if not spec.bibtex:
        return []
    entry = _bibtex_entry(spec.bibtex)
    if entry is None:
        return ["[weaver].bibtex must be one BibTeX entry: @type{key, field = {...}, ...}"]
    problems = []
    key = entry[1]
    if key != spec.resolved_weaver_id:
        problems.append(
            f"[weaver].bibtex key {key!r} must be the weaver id {spec.resolved_weaver_id!r}"
        )
    doi = _BIBTEX_DOI.search(spec.bibtex)
    cited = _CITATION_DOI.search(spec.citation)
    if doi and cited and doi.group(1).lower() != cited.group(1).rstrip(".").lower():
        problems.append(
            f"[weaver].bibtex doi {doi.group(1)} differs from the DOI in [weaver].citation "
            f"({cited.group(1)})"
        )
    return problems


def validate_spec(spec: WeaverSpec) -> list[str]:
    """Return every problem with ``spec`` as a list of strings (empty == valid).

    Reports all problems at once rather than failing on the first, so an agent can
    fix the whole spec in one pass. Structural unloadable problems are raised as
    :class:`SpecError` by the loader instead; this checks *meaning*.
    """
    problems: list[str] = []
    if spec.watch is not None:
        problems += validate_watch(spec.watch, set(spec.backend_policies))
    for retired in spec.retired:
        problems += validate_retired(retired, spec.backends)
    for cap in spec.capabilities:
        if cap.chunk_size is not None and (
            isinstance(cap.chunk_size, bool)
            or not isinstance(cap.chunk_size, int)
            or cap.chunk_size < 1
        ):
            problems.append(f"{cap.id}: chunk_size must be a positive integer")
    for name, table in sorted(spec.backend_policies.items()):
        where = f"[backend.{name}]"
        if name not in spec.backends:
            problems.append(
                f"{where}: {name!r} is not one of [weaver] backends {list(spec.backends)}"
            )
        if "" in table:
            problems.append(f"{where} must be a table of policy keys, not a single value")
            continue
        unknown = sorted(set(table) - set(RequestPolicy.__dataclass_fields__))
        if unknown:
            problems.append(
                f"{where}: unknown keys {unknown}; known: "
                f"{sorted(RequestPolicy.__dataclass_fields__)}"
            )
            continue
        try:
            RequestPolicy.from_json(table)
        except (TypeError, ValueError) as exc:
            problems.append(f"{where}: {exc}")

    # --- weaver-level fields -------------------------------------------------
    if not _DB_NAME_RE.match(spec.db_name):
        problems.append(
            f"db_name {spec.db_name!r} must match ^[a-z][a-z0-9_]*$ "
            "(lowercase, starts with a letter; the package becomes <db_name>_weaver)"
        )
    if spec.weaver_id and not _DB_NAME_RE.match(spec.weaver_id):
        problems.append(f"weaver_id {spec.weaver_id!r} must match ^[a-z][a-z0-9_]*$")

    if spec.kind not in ("lookup", "resolver"):
        problems.append(
            f"kind {spec.kind!r} must be 'lookup' (clean id->data) or 'resolver' "
            "(fuzzy/ambiguous matching with candidates)"
        )

    if spec.api_key not in ("none", "optional", "required"):
        # Never echo the value: someone may have pasted a real key into this field.
        problems.append(
            "api_key must be 'none' (no key needed), 'optional' (works without a key, "
            "better with one), or 'required' (unusable without one). It declares whether "
            "the source needs a key; never put the key itself in the spec."
        )

    for fieldname in ("title", "version", "license", "source_url"):
        if not str(getattr(spec, fieldname)).strip():
            problems.append(f"{fieldname} must be non-empty")

    if not spec.fingerprint_source.strip():
        problems.append("fingerprint_source must be non-empty (how is the data versioned?)")
    elif spec.fingerprint_source.strip().lower() == "unknown":
        problems.append(
            "fingerprint_source must not be 'unknown' — that silently disables "
            "cache invalidation; use a release tag, date, or checksum source"
        )

    if not spec.source_sample.strip():
        problems.append(
            "source_sample must be non-empty — paste a real snippet of the source data "
            "(a few rows / a record). This is the anti-hallucination guard: it proves the "
            "schema you map was observed, not invented."
        )

    if not spec.backends:
        problems.append("at least one backend must be declared (e.g. 'local' or 'api')")

    if not spec.capabilities:
        problems.append("at least one capability must be declared")

    # --- per-capability ------------------------------------------------------
    cap_ids: set[str] = set()
    for cap in spec.capabilities:
        where = f"capability {cap.id!r}" if cap.id else "an unnamed capability"
        if not cap.id:
            problems.append("a capability is missing an id")
        elif cap.id in cap_ids:
            problems.append(f"duplicate capability id {cap.id!r}")
        cap_ids.add(cap.id)

        if not cap.consumes:
            problems.append(f"{where}: consumes must be non-empty")
        for key in cap.consumes:
            if not is_shared_key(key) and key not in spec.new_keys:
                problems.append(
                    f"{where}: consumes {key!r}, which is not a registered shared key. "
                    "Use a key from weaverkit.keys.SHARED_KEYS (so the weaver is reachable), "
                    "or declare it as a new key with a description in the spec's [keys] table."
                )

        for b in cap.backends:
            if b not in spec.backends:
                problems.append(
                    f"{where}: backend {b!r} is not in the weaver's backends {list(spec.backends)}"
                )

        if not cap.groups:
            problems.append(f"{where}: must declare at least one output group")

        group_ids: set[str] = set()
        seen_outputs: dict[str, str] = {}
        for g in cap.groups:
            if not g.id:
                problems.append(f"{where}: an output group is missing an id")
            elif g.id in group_ids:
                problems.append(f"{where}: duplicate output group id {g.id!r}")
            group_ids.add(g.id)

            if not g.outputs:
                problems.append(f"{where}: output group {g.id!r} has no outputs")
            for o in g.outputs:
                if o in seen_outputs:
                    problems.append(
                        f"{where}: output {o!r} appears in both group "
                        f"{seen_outputs[o]!r} and {g.id!r} — outputs must be disjoint across groups"
                    )
                else:
                    seen_outputs[o] = g.id

        if not cap.produces:
            problems.append(f"{where}: produces nothing (groups have no outputs)")

        for gid in cap.always_computed_groups:
            if gid not in group_ids:
                problems.append(
                    f"{where}: always_computed_groups references {gid!r}, which is not "
                    f"a declared output group of this capability ({sorted(group_ids)})"
                )

        produced = set(cap.produces)
        for key in cap.set_outputs:
            if key not in produced:
                problems.append(
                    f"{where}: set_outputs lists {key!r}, which this capability does not "
                    f"produce ({sorted(produced)}) — set_outputs must be a subset of produces"
                )
        for key in cap.lists:
            if key not in produced:
                problems.append(
                    f"{where}: lists names {key!r}, which this capability does not "
                    f"produce ({sorted(produced)}) — lists must be a subset of produces"
                )

        # totals: a capped list and the count of its true size must both be produced,
        # and the count must be computed whenever the list is (same group, or a group
        # the backend always computes), so the total is never silently missing.
        group_of = {o: g.id for g in cap.groups for o in g.outputs}
        for list_type, count_type in sorted(cap.totals.items()):
            if list_type not in produced or count_type not in produced:
                problems.append(
                    f"{where}: totals maps {list_type!r} -> {count_type!r}, but both must be "
                    "outputs of this capability"
                )
            elif list_type == count_type:
                problems.append(f"{where}: totals maps {list_type!r} to itself")
            elif (
                group_of[count_type] != group_of[list_type]
                and group_of[count_type] not in cap.always_computed_groups
            ):
                problems.append(
                    f"{where}: totals count {count_type!r} is in group {group_of[count_type]!r}, "
                    f"not {list_type!r}'s group {group_of[list_type]!r} — put them in one group "
                    "or always compute the count's group"
                )

        # One meaning for every count: a produced ``<thing>.count`` is the total size of
        # a list, so it must be declared as that list's total (counts of anything else
        # get a name that says what they count, e.g. ``<thing>.experiment_count``).
        declared_counts = set(cap.totals.values())
        for type_id in sorted(produced):
            if type_id.endswith(".count") and type_id not in declared_counts:
                problems.append(
                    f"{where}: {type_id!r} is a .count but no list declares it as its total "
                    '— add `totals = { "<list>" = "' + type_id + '" }`, or rename it to say '
                    "what it counts (e.g. '<thing>.experiment_count')"
                )

        seen_params: set[str] = set()
        for p in cap.parameters:
            if not p.name:
                problems.append(f"{where}: a parameter has an empty name")
            if p.name in seen_params:
                problems.append(f"{where}: duplicate parameter name {p.name!r}")
            seen_params.add(p.name)
            if p.type not in PARAM_TYPES:
                problems.append(
                    f"{where}: parameter {p.name!r} has unknown type {p.type!r} "
                    f"(expected one of {list(PARAM_TYPES)})"
                )
            if p.enum and p.default is not None and p.default not in p.enum:
                problems.append(
                    f"{where}: parameter {p.name!r} default {p.default!r} is not in its "
                    f"enum {list(p.enum)}"
                )

    # --- bulk source ---------------------------------------------------------
    if spec.bulk is not None:
        if spec.bulk.backend not in spec.backends:
            problems.append(
                f"[bulk]: backend {spec.bulk.backend!r} is not in the weaver's "
                f"backends {list(spec.backends)}"
            )
        if not spec.bulk.archive_url.strip():
            problems.append("[bulk]: archive_url must be non-empty")
        if not spec.bulk.filename.strip():
            problems.append("[bulk]: filename must be non-empty")

    # --- golden examples -----------------------------------------------------
    for i, gold in enumerate(spec.golden):
        label = f"golden[{i}]"
        cap = spec.capability(gold.capability)
        if cap is None:
            problems.append(
                f"{label}: references capability {gold.capability!r}, which is not declared"
            )
            continue
        consumes = set(cap.consumes)
        produces = set(cap.produces)
        for k in gold.input:
            if k not in consumes:
                problems.append(
                    f"{label}: input key {k!r} is not in capability {cap.id!r} consumes "
                    f"{sorted(consumes)}"
                )
        for k in gold.expect:
            # ``<list>.total`` checks a produced list's true size, not a separate output.
            base = k.removesuffix(".total")
            if k not in produces and base not in produces:
                problems.append(
                    f"{label}: expect key {k!r} is not in capability {cap.id!r} produces "
                    f"{sorted(produces)}"
                )

    # --- [keys] new shared keys ----------------------------------------------
    used = _spec_types(spec)
    for key, text in sorted(spec.new_keys.items()):
        if not _KEY_NAME_RE.match(key):
            problems.append(
                f"[keys] {key!r}: a key name is lowercase, dotted words, e.g. 'drug.name'"
            )
        if is_shared_key(key):
            problems.append(f"[keys] {key!r} is already a registered shared key; use it as is")
        if key not in used:
            problems.append(f"[keys] declares {key!r}, which no capability consumes or produces")
        if not text.strip():
            problems.append(f"[keys] {key!r} needs a description")
        standard = spec.new_key_standards.get(key)
        if standard is None and key.endswith(IDENTIFIER_ENDINGS):
            problems.append(
                f"[keys] {key!r} holds identifiers: give its prefix (the Biolink or "
                'Bioregistry one, e.g. { description = "...", prefix = "CHEBI" }), '
                "text = true, or a reason it has none"
            )
        elif standard is None:
            pass
        elif standard.kind == "text" and (standard.prefix or standard.category or standard.reason):
            problems.append(
                f"[keys] {key!r}: text = true takes no prefix, category or reason; remove "
                "them, or drop text = true if the key holds identifiers"
            )
        elif standard.prefix and standard.reason:
            problems.append(f"[keys] {key!r}: give a prefix or a reason it has none, not both")
        elif standard.kind == "identifier" and not (standard.prefix or standard.reason):
            problems.append(
                f"[keys] {key!r} gives a category but no prefix: add its prefix, or a reason "
                "it has none"
            )

    # --- [types] descriptions -------------------------------------------------
    used = _spec_types(spec)
    for type_id, text in sorted(spec.type_overrides.items()):
        if type_id not in used:
            problems.append(
                f"[types] describes {type_id!r}, which no capability consumes or produces"
            )
        elif not text.strip():
            problems.append(f"[types] description for {type_id!r} is empty")
    problems += bibtex_problems(spec)
    # --- [[local_data]] (#449) ---------------------------------------------------
    seen_data: set[str] = set()
    for data in spec.local_data_specs():
        where = f"[[local_data]] {data.name!r}"
        if data.name in seen_data:
            problems.append(f"{where} is declared twice")
        seen_data.add(data.name)
        if data.artifact not in LOCAL_ARTIFACTS:
            problems.append(f"{where}: artifact must be one of {list(LOCAL_ARTIFACTS)}")
        missing = [b for b in data.backends if b not in spec.backends]
        if missing:
            problems.append(f"{where} feeds {missing}, which are not in [weaver] backends")
        names = {p.name for p in data.params}
        for field_name in re.findall(r"{(\w+)}", data.filename):
            if field_name not in names:
                problems.append(
                    f"{where}: filename uses {{{field_name}}}, which is not a [[local_data.parameter]]"
                )
        for item in data.inputs:
            if item.kind not in LOCAL_INPUT_KINDS:
                problems.append(
                    f"{where} input {item.name!r}: kind must be one of {list(LOCAL_INPUT_KINDS)}"
                )
            if item.kind == "crawl" and item.url:
                problems.append(
                    f"{where} input {item.name!r} is a crawl: its source's fetch() gets it, so it takes no url"
                )

    return problems
