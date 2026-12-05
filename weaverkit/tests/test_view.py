"""Tests for ``weaverkit view`` — network + path projection and HTML rendering.

These build a registry from tiny in-test weavers (no entry-point discovery, no
network) so the projection logic is exercised deterministically. ``discover_registry``
itself is smoke-tested against whatever is installed.
"""

from __future__ import annotations

import json

import pytest
from braidworks.core.braid import BackendPolicy
from braidworks.core.capability import Capability, OutputGroup, WeaverManifest
from braidworks.core.registry import BraidRegistry
from braidworks.core.result import WeaveResult, WeaveStatus
from braidworks.core.strand import StrandSet
from braidworks.core.weaver import BaseWeaver
from weaverkit.view import (
    build_network,
    build_path,
    discover_registry,
    parse_policy,
    render_html,
)


def _weaver(weaver_id, cap_id, consumes, produces, backends, set_outputs=()):
    manifest = WeaverManifest(
        weaver_id=weaver_id,
        version="0.1.0",
        capabilities=(
            Capability(
                id=cap_id,
                consumes=frozenset(consumes),
                produces=frozenset(produces),
                output_groups=(OutputGroup(id="g", outputs=frozenset(produces)),),
                backends=tuple(backends),
                set_outputs=frozenset(set_outputs),
            ),
        ),
    )

    class _W(BaseWeaver):
        MANIFEST = manifest

        def backend_fingerprint(self, backend: str) -> str:
            return f"{weaver_id}-{backend}-v1"

        async def execute(self, capability_id, strand_set, *, requested_outputs, backend):
            return WeaveResult(status=WeaveStatus.NO_MATCH, strand_set=StrandSet(strands=()))

    return _W()


@pytest.fixture
def registry():
    reg = BraidRegistry()
    reg.register(_weaver("alpha", "a1", {"organism.name"}, {"ncbi.taxon.id"}, ("local",)))
    reg.register(_weaver("beta", "b1", {"ncbi.taxon.id"}, {"microbe.trait.x"}, ("local", "api")))
    return reg


# --- network -----------------------------------------------------------------


def test_network_is_bipartite_with_weaver_op_nodes(registry):
    net = build_network(registry)
    op_ids = {n["id"] for n in net["nodes"] if n["kind"] == "op"}
    assert op_ids == {"op:alpha:a1", "op:beta:b1"}
    # every edge touches exactly one op node (type -> op or op -> type)
    for e in net["edges"]:
        assert (e["source"] in op_ids) ^ (e["target"] in op_ids)
    assert net["stats"]["weavers"] == 2
    assert net["stats"]["capabilities"] == 2
    # Only shared keys are nodes: organism.name + ncbi.taxon.id. The leaf
    # microbe.trait.x is payload, not a node (it lives on beta's card).
    assert net["stats"]["types"] == 2
    assert not any(n.get("key") == "microbe.trait.x" for n in net["nodes"])


def test_network_type_nodes_carry_role_and_label(registry):
    net = build_network(registry)
    types = {n["key"]: n for n in net["nodes"] if n["kind"] == "type"}
    assert types["organism.name"]["role"] == "entry"
    assert types["ncbi.taxon.id"]["role"] == "shared"
    # label is the last two dotted segments
    assert types["ncbi.taxon.id"]["label"] == "taxon.id"


def test_network_weaver_list_has_versions_and_backends(registry):
    net = build_network(registry)
    beta = next(w for w in net["weavers"] if w["id"] == "beta")
    assert beta["version"] == "0.1.0"
    assert beta["backends"] == ["api", "local"]


def test_network_weaver_card_data(registry):
    """Each weaver carries the card payload: leaf outputs + detailed capabilities."""
    net = build_network(registry)
    beta = next(w for w in net["weavers"] if w["id"] == "beta")
    assert beta["outputs"] == ["microbe.trait.x"]  # leaf, off-graph
    assert beta["capabilities"][0]["id"] == "b1"
    assert beta["capabilities"][0]["consumes"] == ["ncbi.taxon.id"]
    assert beta["capabilities"][0]["produces"] == ["microbe.trait.x"]
    # the op node also carries its leaf outputs for the on-click card
    beta_op = next(n for n in net["nodes"] if n["id"] == "op:beta:b1")
    assert beta_op["output_leaves"] == ["microbe.trait.x"]
    assert beta_op["output_types"] == []  # no shared outputs (terminal)


def test_network_marks_set_output_fan_edges():
    """A set-valued produced join key marks its producer→key edge as a fan dimension."""
    reg = BraidRegistry()
    reg.register(
        _weaver(
            "fanw",
            "f1",
            {"protein.uniprot.accession"},
            {"pathway.reactome.id"},
            ("api",),
            set_outputs={"pathway.reactome.id"},
        )
    )
    net = build_network(reg)
    op = next(n for n in net["nodes"] if n["id"] == "op:fanw:f1")
    assert op["set_outputs"] == ["pathway.reactome.id"]
    # the produce edge is flagged fan; the consume edge is not
    produce = next(e for e in net["edges"] if e["source"] == "op:fanw:f1")
    assert produce["fan"] is True and produce["target"] == "type:pathway.reactome.id"
    consume = next(e for e in net["edges"] if e["target"] == "op:fanw:f1")
    assert "fan" not in consume
    cap = next(w for w in net["weavers"] if w["id"] == "fanw")["capabilities"][0]
    assert cap["set_outputs"] == ["pathway.reactome.id"]


def test_grid_for_each_tokens_resolve_on_the_server():
    # The browser follows a list by sending the grid's token as `traverse`; the server
    # must resolve that token to the same capability.
    from braidworks.core.traverse import resolve_traversal
    from weaverkit._lookup_ui import loom_data

    reg = BraidRegistry()
    reg.register(
        _weaver(
            "fanw",
            "list_pathways",
            {"protein.uniprot.accession"},
            {"pathway.reactome.id"},
            ("api",),
            set_outputs={"pathway.reactome.id"},
        )
    )
    row = next(r for r in loom_data(reg)["rows"] if r[5])
    assert row[8] == "pathways"  # the relationship name shown to the user
    assert resolve_traversal(reg, row[7]) == ("fanw", "list_pathways")


def test_network_weaver_carries_title_and_reference():
    reg = BraidRegistry()
    from braidworks.core.capability import Provenance

    manifest = WeaverManifest(
        weaver_id="src",
        version="0.1.0",
        title="A demo source",
        provenance=Provenance(
            source_url="https://x.org",
            license="CC-BY-4.0",
            citation="https://doi/x",
            attribution="X Group",
        ),
        capabilities=(
            Capability(
                id="c",
                consumes=frozenset({"organism.name"}),
                produces=frozenset({"ncbi.taxon.id"}),
                output_groups=(OutputGroup(id="g", outputs=frozenset({"ncbi.taxon.id"})),),
                backends=("api",),
            ),
        ),
    )

    class _W(BaseWeaver):
        MANIFEST = manifest

        def backend_fingerprint(self, backend):
            return "src-api-v1"

        async def execute(self, *a, **k):
            return WeaveResult(status=WeaveStatus.NO_MATCH, strand_set=StrandSet(strands=()))

    reg.register(_W())
    w = build_network(reg)["weavers"][0]
    assert w["title"] == "A demo source"
    assert w["provenance"]["license"] == "CC-BY-4.0"
    assert "attribution required" in w["reference"]


# --- path --------------------------------------------------------------------


def test_path_projects_the_real_braid(registry):
    path = build_path(
        registry,
        frozenset({"organism.name"}),
        frozenset({"microbe.trait.x"}),
        policy=BackendPolicy.LOCAL_FIRST,
    )
    assert path["step_count"] == 2
    ops = [n for n in path["nodes"] if n["kind"] == "op"]
    assert {o["weaver"] for o in ops} == {"alpha", "beta"}
    # backend policy is reflected on the op nodes
    beta_op = next(o for o in ops if o["weaver"] == "beta")
    assert beta_op["primary_backend"] == "local"
    assert beta_op["fallback_backends"] == ["api"]
    # waves: alpha must run before beta
    assert path["waves"] == [[0], [1]]


# --- run lineage (cardinality fan-out trace) ---------------------------------


def _leaf(entity_id, parent_id, strands, completion):
    return {
        "entity_id": entity_id,
        "parent_id": parent_id,
        "strands": {t: {"value": v} for t, v in strands.items()},
        "completion": completion,
        "requires_review": False,
        "warnings": [],
        "errors": [],
    }


def _ok_step(cap, produced):
    return {"capability_id": cap, "backend": "local", "status": "ok", "produced": produced}


ACC = "protein.uniprot.accession"
PW = "pathway.reactome.id"


def test_run_view_single_level_fan():
    from weaverkit.view import build_run_views

    pathways = [_ok_step("reactome.pathways", [PW])]
    result = {
        "resolved": [
            _leaf("e0#0", "e0", {ACC: "P1", PW: "R-1"}, pathways),
            _leaf("e0#1", "e0", {ACC: "P1", PW: "R-2"}, pathways),
            _leaf("e0#2", "e0", {ACC: "P1", PW: "R-3"}, pathways),
        ]
    }
    views, dropped = build_run_views(result, BraidRegistry())
    assert dropped == 0 and len(views) == 1
    v = views[0]
    assert v["leaves"] == 3
    in_node = next(n for n in v["nodes"] if n["id"] == "run:e0:in")
    assert in_node["role"] == "entry" and "P1" in in_node["label"]
    # the fork fans into one value node per leaf
    fan_edges = [e for e in v["edges"] if e.get("fan")]
    assert len(fan_edges) == 3
    leaf_res = {n["id"] for n in v["nodes"] if n["id"].startswith("run:e0#")}
    assert leaf_res == {"run:e0#0:res:0", "run:e0#1:res:0", "run:e0#2:res:0"}


def test_run_view_enrichment_after_fork_is_per_leaf():
    from weaverkit.view import build_run_views

    comp = [
        _ok_step("reactome.pathways", [PW]),
        _ok_step("reactome.detail", ["pathway.reactome.names"]),
    ]
    result = {
        "resolved": [
            _leaf("e0#0", "e0", {ACC: "P1", PW: "R-1", "pathway.reactome.names": "Alpha"}, comp),
            _leaf("e0#1", "e0", {ACC: "P1", PW: "R-2", "pathway.reactome.names": "Beta"}, comp),
        ]
    }
    views, _ = build_run_views(result, BraidRegistry())
    v = views[0]
    # the post-fork enrichment op is materialized per leaf (one branch each)
    detail_ops = [
        n for n in v["nodes"] if n["kind"] == "op" and n["capability"] == "reactome.detail"
    ]
    assert len(detail_ops) == 2
    assert {n["id"] for n in detail_ops} == {"run:e0#0:op:1", "run:e0#1:op:1"}


def test_run_view_groups_by_originating_input():
    from weaverkit.view import build_run_views

    pw = [_ok_step("reactome.pathways", [PW])]
    result = {
        "resolved": [
            _leaf("e0#0", "e0", {ACC: "P1", PW: "R-1"}, pw),
            _leaf("e0#1", "e0", {ACC: "P1", PW: "R-2"}, pw),
            _leaf("e1#0", "e1", {ACC: "P2", PW: "R-9"}, pw),
        ]
    }
    views, dropped = build_run_views(result, BraidRegistry())
    assert dropped == 0 and len(views) == 2  # one view per input


def test_run_view_caps_roots_and_reports_dropped():
    from weaverkit.view import build_run_views

    pw = [_ok_step("reactome.pathways", [PW])]
    result = {"resolved": [_leaf(f"e{i}", f"e{i}", {ACC: f"P{i}", PW: "R"}, pw) for i in range(5)]}
    views, dropped = build_run_views(result, BraidRegistry(), max_roots=2)
    assert len(views) == 2 and dropped == 3


def test_run_view_no_fan_single_leaf():
    from weaverkit.view import build_run_views

    # a non-fanned run: one leaf, no parent — a linear trace, no fan edges.
    result = {
        "resolved": [
            _leaf("e0", None, {ACC: "P1", PW: "R-1"}, [_ok_step("reactome.pathways", [PW])])
        ]
    }
    views, _ = build_run_views(result, BraidRegistry())
    assert len(views) == 1 and views[0]["leaves"] == 1
    assert not any(e.get("fan") for e in views[0]["edges"])


def test_run_views_embed_in_payload():
    from weaverkit.view import build_run_views

    pw = [_ok_step("reactome.pathways", [PW])]
    result = {"resolved": [_leaf("e0#0", "e0", {ACC: "P1", PW: "R-1"}, pw)]}
    runs, _ = build_run_views(result, BraidRegistry())
    data = {"meta": {"problems": []}, "network": {"weavers": []}, "paths": [], "runs": runs}
    assert json.loads(json.dumps(data))["runs"] == runs


# --- policy + render ---------------------------------------------------------


def test_parse_policy_roundtrips_and_rejects_garbage():
    assert parse_policy("api_first") is BackendPolicy.API_FIRST
    with pytest.raises(ValueError):
        parse_policy("nonsense")


def _injected(html, name):
    marker = f"const {name} = "
    start = html.index(marker) + len(marker)
    return json.loads(html[start : html.index(";\n", start)].replace("<\\/", "</"))


def test_render_html_is_the_offline_sources_page(registry):
    # The static copy is the Sources grid of the same app, with no server parts.
    html = render_html(registry)
    assert "__LOOM__" not in html and "__STATIC__" not in html
    assert _injected(html, "STATIC") is True and _injected(html, "ROUTE") == [None, None]
    loom = _injected(html, "LOOM")
    caps = sum(len(m.capabilities) for m in registry.manifests())
    assert len(loom["rows"]) == caps and set(loom["weavers"]) == {
        m.weaver_id for m in registry.manifests()
    }
    assert 'id="view-sources"' in html and 'aria-label="Braidworks home"' in html


def test_render_html_opens_on_a_route(registry):
    keys = [k for k, *_ in _injected(render_html(registry), "LOOM")["keys"]]
    html = render_html(registry, start=keys[0], end=keys[-1])
    assert _injected(html, "ROUTE") == [keys[0], keys[-1]]


# --- discovery (smoke) -------------------------------------------------------


def test_discover_registry_returns_a_registry():
    discovery = discover_registry()
    assert isinstance(discovery.registry, BraidRegistry)
    assert isinstance(discovery.problems, list)
