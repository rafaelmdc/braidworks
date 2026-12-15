"""Braider — finds routes through the capability graph and emits a serializable Braid.

MVP algorithm:
  1. Only single-input capabilities are in the graph.
  2. Remove capabilities with no backend allowed by the policy. For each target
     type not already available, run Dijkstra from the available
     types to the target.
  3. Collect every (weaver_id, capability_id, input_type, output_type) edge used.
  4. Coalesce by (weaver_id, capability_id, input_type) into one invocation each.
  5. Topologically sort steps by data dependency.
  6. Assign backends per invocation by intersecting the policy with capability.backends.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import NoReturn

import networkx as nx

from braidworks.core.availability import require_capability
from braidworks.core.braid import BackendPolicy, Braid, CapabilityInvocation
from braidworks.core.exceptions import BackendUnavailable, NoPathError, NoPlanError
from braidworks.core.registry import BraidRegistry


def _without(graph: nx.MultiDiGraph, exclude: frozenset[tuple[str, str]]) -> nx.MultiDiGraph:
    """A copy of ``graph`` with every excluded ``(weaver, capability)`` edge removed.

    On the multigraph this drops only the matching parallel edge(s); an interchangeable
    source on the same ``A→B`` pair survives, which is what lets a reroute switch onto it."""
    pruned = graph.copy()
    doomed = [
        (u, v, key)
        for u, v, key, data in graph.edges(keys=True, data=True)
        if (data["weaver_id"], data["capability_id"]) in exclude
    ]
    pruned.remove_edges_from(doomed)
    return pruned


def _best_edge(graph: nx.MultiDiGraph, u: str, v: str) -> dict:
    """The cheapest parallel ``u→v`` edge's data, ties broken stably by weaver then
    capability id, so a plan over interchangeable sources is deterministic."""
    parallels = graph.get_edge_data(u, v)  # {key: data}
    return min(
        parallels.values(),
        key=lambda d: (d["cost"], d["weaver_id"], d["capability_id"]),
    )


@dataclass
class _InvocationSpec:
    """Mutable accumulator before a CapabilityInvocation is finalized."""

    weaver_id: str
    capability_id: str
    input_type: str
    output_types: set[str] = field(default_factory=set)


class Braider:
    def __init__(self, registry: BraidRegistry) -> None:
        self._registry = registry

    def plan(
        self,
        available_types: frozenset[str],
        target_types: frozenset[str],
        *,
        backend_policy: BackendPolicy = BackendPolicy.LOCAL_FIRST,
        exclude: frozenset[tuple[str, str]] = frozenset(),
    ) -> Braid:
        """Route from ``available_types`` to ``target_types`` across the capability graph.

        ``exclude`` drops specific ``(weaver_id, capability_id)`` edges before routing —
        used to **re-plan around a failed node**: when a step errors mid-braid, the
        executor calls ``plan`` again with that capability excluded, so the planner finds
        an alternate path to the still-missing targets if the graph offers one.
        """
        graph = self._registry.build_graph()
        if exclude:
            graph = _without(graph, exclude)
        # Policy constrains routing, not just the backend assigned after a path
        # has been chosen. Full declarations are consulted only if routing fails.
        allowed = frozenset(backend_policy.preference_order)
        unsupported = frozenset(
            (manifest.weaver_id, cap.id)
            for manifest in self._registry.manifests()
            for cap in manifest.capabilities
            if not allowed.intersection(cap.backends)
        )
        if unsupported:
            graph = _without(graph, unsupported)

        # 2–3. Route to each not-yet-available target and collect edges used.
        specs: dict[tuple[str, str, str], _InvocationSpec] = {}
        sources = frozenset(t for t in available_types if t in graph)
        for target in target_types:
            if target in available_types:
                continue  # already satisfied; no step needed
            try:
                path = self._route(graph, sources, target)
            except NoPathError:
                self._explain_blocked_route(available_types, target, backend_policy, exclude)
            for u, v in pairwise(path):
                data = _best_edge(graph, u, v)
                key = (data["weaver_id"], data["capability_id"], u)
                spec = specs.get(key)
                if spec is None:
                    spec = _InvocationSpec(data["weaver_id"], data["capability_id"], u)
                    specs[key] = spec
                spec.output_types.add(v)

        # 5. Order steps so each step's inputs are produced before it runs.
        ordered_specs = self._topological_order(list(specs.values()))

        # 6. Assign backends and build the final invocations.
        steps = tuple(self._build_invocation(spec, backend_policy) for spec in ordered_specs)

        # The braid's starting types come from the routed inputs: a widened alternative
        # is optional (any one suffices), never something the caller must supply.
        all_inputs = frozenset(t for s in steps for t in s.input_types)
        all_outputs = frozenset(t for s in steps for t in s.output_types)
        steps = self._widen_alternative_inputs(steps, available_types)
        return Braid(
            steps=steps,
            from_types=all_inputs - all_outputs,
            to_types=target_types,
        )

    def plan_capability(
        self,
        weaver_id: str,
        capability_id: str,
        *,
        backend_policy: BackendPolicy = BackendPolicy.LOCAL_FIRST,
    ) -> Braid:
        """Build a one-step braid for an *explicit* capability, bypassing routing.

        The type planner routes on types and never selects a capability whose
        produced types are already reachable — in particular a **self-loop**
        (``consumes == produces``, e.g. ``list_orthologs`` gene id -> gene ids).
        Traversal/fan-out (``--for-each`` / ``--traverse``) names the capability
        directly, so this constructs its invocation without going through Dijkstra.
        Requires a single-input capability (every fan capability is single-input).
        """
        try:
            cap = require_capability(self._registry.get_weaver(weaver_id), capability_id)
        except BackendUnavailable as exc:
            raise NoPlanError(str(exc)) from None
        if len(cap.consumes) != 1:
            raise NoPlanError(
                f"{weaver_id}.{capability_id}: traversal needs a single-input "
                f"capability, but it consumes {sorted(cap.consumes)}"
            )
        (source,) = tuple(cap.consumes)
        spec = _InvocationSpec(weaver_id, capability_id, source, set(cap.produces))
        invocation = self._build_invocation(spec, backend_policy)
        return Braid(
            steps=(invocation,),
            from_types=frozenset(cap.consumes),
            to_types=frozenset(cap.produces),
        )

    def _explain_blocked_route(
        self,
        available: frozenset[str],
        target: str,
        policy: BackendPolicy,
        exclude: frozenset[tuple[str, str]],
    ) -> NoReturn:
        graph = self._registry.build_graph(declared=True)
        if exclude:
            graph = _without(graph, exclude)
        path = self._route(
            graph, frozenset(t for t in available if t in graph), target, stable=True
        )
        blockers = []
        unset: list[str] = []  # sources whose local data, once set up, would unblock this
        for u, v in pairwise(path):
            data = _best_edge(graph, u, v)
            wid, cid = data["weaver_id"], data["capability_id"]
            full = self._registry.get_declared_manifest(wid).capability(cid)
            active = self._registry.get_manifest(wid).capability(cid)
            enabled = active.backends if active else ()
            if not set(enabled).intersection(policy.preference_order):
                disabled = sorted(set(full.backends) - set(enabled))
                context = f"{wid} / {cid}: supported backends {', '.join(full.backends)}"
                if disabled:
                    context += f"; not enabled: {', '.join(disabled)}"
                    if "local" in disabled:
                        unset.append(wid)
                if enabled:
                    context += f"; enabled: {', '.join(enabled)}"
                blockers.append(context)
        from braidworks.core.localdata import sources as local_sources

        with_data = local_sources()
        commands = [f"braidworks setup {w}" for w in dict.fromkeys(unset) if w in with_data]
        hint = (
            " Set up the local data with: " + "; ".join(commands) + "."
            if commands
            else " Enable a supported backend or choose a policy that permits it."
        )
        raise NoPlanError(
            f"Cannot plan to {target!r} under policy {policy.value}: "
            + "; ".join(dict.fromkeys(blockers))
            + "."
            + hint
        )

    def _route(
        self, graph: nx.MultiDiGraph, sources: frozenset[str], target: str, *, stable: bool = False
    ) -> list[str]:
        if target not in graph:
            raise NoPathError(f"no capability produces {target!r}")
        if not sources:
            raise NoPathError(f"no available type can reach {target!r} (no source types in graph)")
        try:
            _, path = nx.multi_source_dijkstra(
                graph, sorted(sources) if stable else set(sources), target=target, weight="cost"
            )
        except nx.NetworkXNoPath:
            raise NoPathError(f"no route from available types to {target!r}") from None
        return path

    def _topological_order(self, specs: list[_InvocationSpec]) -> list[_InvocationSpec]:
        if len(specs) <= 1:
            return specs
        dag = nx.DiGraph()
        dag.add_nodes_from(range(len(specs)))
        for i, consumer in enumerate(specs):
            for j, producer in enumerate(specs):
                if i != j and consumer.input_type in producer.output_types:
                    dag.add_edge(j, i)  # producer must run before consumer
        order = list(nx.topological_sort(dag))
        return [specs[i] for i in order]

    def _widen_alternative_inputs(
        self, steps: tuple[CapabilityInvocation, ...], available_types: frozenset[str]
    ) -> tuple[CapabilityInvocation, ...]:
        """Let an alternative-input step take any alternative the braid provides.

        Routing picks one input edge per step, so a ``consumes_any`` step was tied to that
        one alternative: Disbiome fed ``ncbi.taxon.species_id`` never ran for a genus,
        which has a taxon id but no species id. The step now lists every alternative that
        is available or produced by another step, and runs on whichever an entity has.
        """
        widened = []
        for index, step in enumerate(steps):
            cap = self._registry.get_capability(step.weaver_id, step.capability_id)
            if cap.consumes_any:
                # What the other steps' capabilities produce, not only the outputs the
                # route asked of them: a step may return more (always-computed groups).
                # If an alternative turns out absent, the routed one still feeds the step.
                # Only earlier steps (the tuple is in run order), so no cycle can form.
                provided = set(available_types)
                for other in steps[:index]:
                    provided |= self._registry.get_capability(
                        other.weaver_id, other.capability_id
                    ).produces
                inputs = step.input_types | (cap.consumes & provided)
                if inputs != step.input_types:
                    step = replace(step, input_types=frozenset(inputs))
            widened.append(step)
        return tuple(widened)

    def _build_invocation(
        self, spec: _InvocationSpec, backend_policy: BackendPolicy
    ) -> CapabilityInvocation:
        cap = self._registry.get_capability(spec.weaver_id, spec.capability_id)

        # Intersect the policy preference with the capability's declared backends.
        filtered = [b for b in backend_policy.preference_order if b in cap.backends]
        if not filtered:
            raise NoPlanError(
                f"{spec.weaver_id}.{spec.capability_id}: policy {backend_policy.value} "
                f"yields no backend from declared {cap.backends}"
            )
        primary, *fallbacks = filtered
        fallback_backends = tuple(fallbacks)
        # Fallback conditions only matter when there is a backend to fall back to.
        fallback_on = backend_policy.default_fallback_on if fallback_backends else frozenset()
        return CapabilityInvocation(
            weaver_id=spec.weaver_id,
            capability_id=spec.capability_id,
            input_types=frozenset({spec.input_type}),
            output_types=frozenset(spec.output_types),
            primary_backend=primary,
            fallback_backends=fallback_backends,
            fallback_on=fallback_on,
        )
