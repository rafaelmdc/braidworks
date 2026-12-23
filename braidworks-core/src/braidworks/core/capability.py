"""OutputGroup, Capability, WeaverManifest — the declarative capability model."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any


@dataclass(frozen=True)
class OutputGroup:
    """A set of outputs computed together from one underlying operation.

    Requesting any output in a group triggers the whole group; requesting
    nothing from a group skips it entirely. Internal execution ordering and
    dependencies are the weaver's concern — there is deliberately no
    ``depends_on`` or ``marginal_cost`` here.
    """

    id: str
    outputs: frozenset[str]

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "outputs": sorted(self.outputs)}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> OutputGroup:
        return cls(id=data["id"], outputs=frozenset(data["outputs"]))


PARAM_TYPES = frozenset({"string", "int", "float", "bool"})


@dataclass(frozen=True)
class Parameter:
    """A per-query knob a capability accepts beyond its input strands.

    Parameters are *refinements* (filters, sort, page size, thresholds), not
    identifiers — the planner never routes on them. A caller may pass values per
    run; an unset parameter falls back to ``default`` (so omitting every parameter
    reproduces the historical behaviour exactly). ``enum`` (when non-empty)
    restricts the accepted values. ``type`` is one of :data:`PARAM_TYPES` and drives
    coercion of string inputs (e.g. from the CLI).
    """

    name: str
    type: str = "string"
    enum: tuple[Any, ...] = ()
    default: Any = None
    description: str = ""

    def __post_init__(self) -> None:
        if self.type not in PARAM_TYPES:
            raise ValueError(
                f"parameter {self.name!r}: unknown type {self.type!r} "
                f"(expected one of {sorted(PARAM_TYPES)})"
            )
        if self.enum and self.default is not None and self.default not in self.enum:
            raise ValueError(
                f"parameter {self.name!r}: default {self.default!r} not in enum {list(self.enum)}"
            )

    def coerce(self, value: Any) -> Any:
        """Coerce a raw (possibly string, e.g. CLI) value to this parameter's type."""
        if value is None:
            return None
        try:
            if self.type == "int":
                return int(value)
            if self.type == "float":
                return float(value)
            if self.type == "bool":
                if isinstance(value, bool):
                    return value
                return str(value).strip().lower() in ("1", "true", "yes", "on")
            return str(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"parameter {self.name!r}: cannot coerce {value!r} to {self.type}"
            ) from exc

    def validate(self, value: Any) -> Any:
        """Coerce ``value`` and check it against ``enum``; return the effective value."""
        coerced = self.coerce(value)
        if self.enum and coerced not in self.enum:
            raise ValueError(
                f"parameter {self.name!r}: {coerced!r} not in allowed values {list(self.enum)}"
            )
        return coerced

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "enum": list(self.enum),
            "default": self.default,
            "description": self.description,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Parameter:
        return cls(
            name=data["name"],
            type=data.get("type", "string"),
            enum=tuple(data.get("enum", ())),
            default=data.get("default"),
            description=data.get("description", ""),
        )


@dataclass(frozen=True)
class Capability:
    """One declared operation: consumes input types, produces output types."""

    id: str
    consumes: frozenset[str]
    produces: frozenset[str]
    output_groups: tuple[OutputGroup, ...]
    backends: tuple[str, ...]
    max_batch_size: int | None = None
    cost: float = 1.0
    # Group ids the backend always computes internally, even when none of their
    # outputs were requested (e.g. a resolver always resolves name->id "core"
    # before fetching lineage). Unioned into WeaveResult.computed_groups so the
    # cache key isn't under-reported. Does not, by itself, emit those outputs.
    always_computed_groups: frozenset[str] = frozenset()
    # Produced join keys that are intrinsically **one→many** (cardinality fan-out):
    # the strand carries a *list* of values, and the executor may fork the entity one
    # child per value (per ``ExpandPolicy``) so the braid continues for each. Must be a
    # subset of ``produces``. Empty (the default) means every output is scalar — the
    # historical behaviour, so nothing forks unless a weaver opts a key in.
    set_outputs: frozenset[str] = frozenset()
    # Alternative inputs (OR-consume). By default ``consumes`` is **conjunctive** — the
    # capability needs *all* of those types together (and a multi-input capability is not
    # routed by the planner's type→type graph). When ``consumes_any`` is set, ``consumes``
    # is instead a set of **alternatives**: any *one* present input suffices, and the
    # backend dispatches on whichever is supplied. The graph then offers an edge from
    # *each* alternative input to each produced type, so one capability can serve many
    # interchangeable inputs (e.g. a UniProt ID-mapping ``{gene id, ensembl id, …} →
    # accession``). Requires ``consumes`` to be non-empty (enforced by the registry).
    consumes_any: bool = False
    # Per-query knobs this capability accepts (filters, sort, page size, thresholds).
    # Declarative, validated, and defaulted; the planner never routes on them. Empty
    # (the default) means the capability takes no parameters.
    parameters: tuple[Parameter, ...] = ()
    # Deprecated ``.count`` aliases: ``{list_type: count_type}``, e.g.
    # ``{"structure.pdb.ids": "structure.pdb.count"}``. A list's size now travels on
    # the list itself (a backend returns a ``Listing``); the mapper derives the count
    # strand from it, so existing ``want=[…count]`` calls keep working. Both types
    # must be produced here. Excluded from the hash (a dict) but part of equality.
    totals: dict[str, str] = field(default_factory=dict, hash=False)
    # Produced outputs that are lists (e.g. ``structure.pdb.ids``). They always read
    # back as a ``Listing`` that knows its size: complete unless the backend returned a
    # partial ``Listing``. ``totals`` keys and ``set_outputs`` count as lists too.
    lists: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        for list_type, count_type in self.totals.items():
            if list_type == count_type or not {list_type, count_type} <= self.produces:
                raise ValueError(
                    f"capability {self.id!r}: totals entry {list_type!r} -> {count_type!r} "
                    "must map one produced list type to a different produced count type"
                )
        unknown_lists = self.lists - self.produces
        if unknown_lists:
            raise ValueError(
                f"capability {self.id!r}: lists must be produced; unknown: {sorted(unknown_lists)}"
            )
        extra = self.set_outputs - self.produces
        if extra:
            raise ValueError(f"set_outputs must be a subset of produces; unknown: {sorted(extra)}")
        names = [p.name for p in self.parameters]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"capability {self.id!r}: duplicate parameter names: {sorted(dupes)}")

    def resolve_params(self, given: dict[str, Any] | None) -> dict[str, Any]:
        """Validate caller params against the declaration and overlay defaults.

        Returns the *effective* params (declared defaults, with caller values
        validated/coerced on top). Raises ``ValueError`` on an unknown parameter
        name or a value outside an ``enum``. With no declared parameters and no
        caller values, returns ``{}`` — identical to the historical behaviour.
        """
        given = given or {}
        by_name = {p.name: p for p in self.parameters}
        unknown = set(given) - set(by_name)
        if unknown:
            raise ValueError(
                f"capability {self.id!r}: unknown parameter(s) {sorted(unknown)}; "
                f"accepted: {sorted(by_name)}"
            )
        effective: dict[str, Any] = {
            p.name: p.default for p in self.parameters if p.default is not None
        }
        for name, value in given.items():
            effective[name] = by_name[name].validate(value)
        return effective

    def triggered_groups(self, requested: frozenset[str]) -> frozenset[str]:
        """Group ids containing at least one of the requested outputs."""
        return frozenset(g.id for g in self.output_groups if g.outputs & requested)

    @property
    def list_outputs(self) -> frozenset[str]:
        """Every produced sized list: ``lists``, ``totals`` keys and ``set_outputs``."""
        return self.lists | frozenset(self.totals) | self.set_outputs

    def outputs_to_compute(self, requested: frozenset[str]) -> frozenset[str]:
        """Union of every triggered group's outputs, intersected with ``produces``.

        A weaver must produce exactly these externally; it may compute more
        internally and report them via ``WeaveResult.computed_groups``.
        """
        triggered = self.triggered_groups(requested)
        out: set[str] = set()
        for g in self.output_groups:
            if g.id in triggered:
                out |= g.outputs
        return frozenset(out & self.produces)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "consumes": sorted(self.consumes),
            "produces": sorted(self.produces),
            "output_groups": [g.to_json() for g in self.output_groups],
            "backends": list(self.backends),
            "max_batch_size": self.max_batch_size,
            "cost": self.cost,
            "always_computed_groups": sorted(self.always_computed_groups),
            "set_outputs": sorted(self.set_outputs),
            "consumes_any": self.consumes_any,
            "parameters": [p.to_json() for p in self.parameters],
            **({"totals": dict(sorted(self.totals.items()))} if self.totals else {}),
            **({"lists": sorted(self.lists)} if self.lists else {}),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Capability:
        return cls(
            id=data["id"],
            consumes=frozenset(data["consumes"]),
            produces=frozenset(data["produces"]),
            output_groups=tuple(OutputGroup.from_json(g) for g in data["output_groups"]),
            backends=tuple(data["backends"]),
            max_batch_size=data.get("max_batch_size"),
            cost=data.get("cost", 1.0),
            always_computed_groups=frozenset(data.get("always_computed_groups", ())),
            set_outputs=frozenset(data.get("set_outputs", ())),
            consumes_any=data.get("consumes_any", False),
            parameters=tuple(Parameter.from_json(p) for p in data.get("parameters", ())),
            totals=dict(data.get("totals", {})),
            lists=frozenset(data.get("lists", ())),
        )


@dataclass(frozen=True)
class Provenance:
    """Where a weaver's data comes from and how it must be credited.

    Mirrors the structured ``[weaver]`` source/license fields in ``weaver.spec.toml``
    so a *running* braid can introspect which source each weaver drew on and emit the
    references that source requires. ``license`` is a short identifier (ideally SPDX,
    e.g. ``CC-BY-4.0`` / ``CC0-1.0``); ``citation`` is the DOI or reference text;
    ``attribution`` names the provider to credit (e.g. ``UniProt Consortium``). All
    fields are optional so a manifest without provenance is still valid.
    """

    source_url: str = ""
    license: str = ""
    citation: str = ""
    attribution: str = ""
    bibtex: str = ""

    def is_empty(self) -> bool:
        return not (
            self.source_url or self.license or self.citation or self.attribution or self.bibtex
        )

    def to_json(self) -> dict[str, Any]:
        out = {
            "source_url": self.source_url,
            "license": self.license,
            "citation": self.citation,
            "attribution": self.attribution,
        }
        if self.bibtex:
            out["bibtex"] = self.bibtex
        return out

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Provenance:
        return cls(
            source_url=data.get("source_url", ""),
            license=data.get("license", ""),
            citation=data.get("citation", ""),
            attribution=data.get("attribution", ""),
            bibtex=data.get("bibtex", ""),
        )


@dataclass(frozen=True)
class TypeStandard:
    """A type's place in a shared identifier standard: its CURIE prefix and category.

    Domain-neutral strings, copied from the toolkit's key table into each weaver's
    manifest. ``prefix`` is empty for a type with no registered prefix; ``text`` marks
    free text or names, which are never prefixed. ``reason`` says why an identifier
    type has no prefix.
    """

    prefix: str = ""
    category: str = ""
    text: bool = False
    reason: str = ""

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.prefix:
            data["prefix"] = self.prefix
        if self.category:
            data["category"] = self.category
        if self.text:
            data["text"] = True
        if self.reason:
            data["reason"] = self.reason
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TypeStandard:
        return cls(
            prefix=data.get("prefix", ""),
            category=data.get("category", ""),
            text=bool(data.get("text", False)),
            reason=data.get("reason", ""),
        )


@dataclass(frozen=True)
class Retirement:
    """A source, or some of its backends, no longer works for good: its provider shut it
    down. Routes leave it out and ``doctor`` says why; a local copy keeps working when
    only the API retired. Declared in the spec's ``[[retired]]`` (#461)."""

    since: str  # YYYY-MM-DD
    reason: str
    backends: tuple[str, ...] = ()  # empty: the whole source
    replacement: str = ""  # a source that covers it now, if any

    def covers(self, backend: str) -> bool:
        return not self.backends or backend in self.backends

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"since": self.since, "reason": self.reason}
        if self.backends:
            data["backends"] = list(self.backends)
        if self.replacement:
            data["replacement"] = self.replacement
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Retirement:
        return cls(
            since=data["since"],
            reason=data["reason"],
            backends=tuple(data.get("backends", ())),
            replacement=data.get("replacement", ""),
        )


@dataclass(frozen=True)
class WeaverManifest:
    """Static declaration of a weaver's capabilities. Read before instantiation."""

    weaver_id: str
    version: str
    capabilities: tuple[Capability, ...] = field(default_factory=tuple)
    provenance: Provenance | None = None
    # One-line human description (mirrors the spec's ``title``). Optional and purely
    # descriptive — surfaced by tooling (e.g. the network view's info card). Defaults
    # to "" so a manifest without it is still valid.
    title: str = ""
    # One-line meaning of each type this weaver consumes or produces, keyed by type id
    # (generated from the spec, defaulting to weaverkit's key registry). Lets users find
    # fields by meaning (``braidworks.find``) without the toolkit installed. Optional:
    # empty for weavers generated before descriptions existed. Excluded from the hash
    # (a dict is unhashable) but part of equality.
    type_descriptions: dict[str, str] = field(default_factory=dict, hash=False)
    # Each type's identifier standard (CURIE prefix, category), from the toolkit's key
    # table. Optional: empty for weavers generated before standards existed.
    type_standards: dict[str, TypeStandard] = field(default_factory=dict, hash=False)
    # What of this source has retired, for good (#461). Empty for a working source.
    retired: tuple[Retirement, ...] = ()

    def capability(self, capability_id: str) -> Capability | None:
        for c in self.capabilities:
            if c.id == capability_id:
                return c
        return None

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "weaver_id": self.weaver_id,
            "version": self.version,
            "capabilities": [c.to_json() for c in self.capabilities],
        }
        if self.provenance is not None:
            data["provenance"] = self.provenance.to_json()
        if self.title:
            data["title"] = self.title
        if self.type_descriptions:
            data["type_descriptions"] = dict(sorted(self.type_descriptions.items()))
        if self.type_standards:
            data["type_standards"] = {
                type_id: standard.to_json()
                for type_id, standard in sorted(self.type_standards.items())
            }
        if self.retired:
            data["retired"] = [r.to_json() for r in self.retired]
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> WeaverManifest:
        prov = data.get("provenance")
        return cls(
            weaver_id=data["weaver_id"],
            version=data["version"],
            capabilities=tuple(Capability.from_json(c) for c in data["capabilities"]),
            provenance=Provenance.from_json(prov) if prov is not None else None,
            title=data.get("title", ""),
            type_descriptions=dict(data.get("type_descriptions", {})),
            type_standards={
                type_id: TypeStandard.from_json(value)
                for type_id, value in data.get("type_standards", {}).items()
            },
            retired=tuple(Retirement.from_json(r) for r in data.get("retired", ())),
        )

    def without_retired(self) -> WeaverManifest:
        """This manifest as routing sees it: retired backends left out of each capability,
        and a capability with none left out entirely."""
        if not self.retired:
            return self
        if any(not r.backends for r in self.retired):
            return replace(self, capabilities=())
        capabilities = []
        for cap in self.capabilities:
            if not cap.backends:  # every backend: a partial retirement cannot narrow it
                capabilities.append(cap)
                continue
            kept = tuple(b for b in cap.backends if not any(r.covers(b) for r in self.retired))
            if kept:
                capabilities.append(replace(cap, backends=kept))
        return replace(self, capabilities=tuple(capabilities))
