"""Braidworks as an MCP server: tools that keep review status, gaps and citations (#437)."""

from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("mcp")

from braidworks.core.mcp_server import build_server
from tests.test_ro_crate import WANT, _registry


def _call(name: str, arguments: dict) -> dict:
    server = build_server(registry_factory=_registry)
    result = asyncio.run(server.call_tool(name, arguments))
    assert not result.is_error, result.content
    return result.structured_content


def test_lists_its_tools():
    server = build_server(registry_factory=_registry)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert names == {"get", "find", "path", "sources"}


def test_get_keeps_status_review_gaps_and_citations():
    out = _call("get", {"inputs": ["P1", "AMB", "MISS"], "have": "protein.query", "want": WANT})
    assert out["counts"] == {"resolved": 1, "review": 1, "unresolved": 1, "error": 0}
    first = out["rows"][0]
    assert first["status"] == "resolved"
    assert first["values"]["structure.pdb.ids"] == ["pdb:ACC_P1-1", "pdb:ACC_P1-2"]
    assert first["list_sizes"]["structure.pdb.ids"] == {
        "returned": 2,
        "total": 5,
        "complete": False,
    }
    review = out["review"][0]
    assert review["input"] == "AMB" and len(review["candidates"]) == 2
    assert "uniprot" in {ref["source"] for ref in out["references"]}
    assert "status" in out["how_to_read"]


def test_get_caps_rows_and_says_so():
    out = _call(
        "get",
        {"inputs": ["P1", "P2", "MISS"], "have": "protein.query", "want": WANT, "max_rows": 2},
    )
    assert len(out["rows"]) == 2
    assert out["rows_total"] == 3 and out["truncated"] is True


def test_get_reports_a_bad_request_as_a_clear_tool_error():
    from mcp.server.mcpserver.exceptions import ToolError

    server = build_server(registry_factory=_registry)
    with pytest.raises(ToolError, match="Nothing installed accepts `no.such`"):
        asyncio.run(server.call_tool("get", {"inputs": ["P1"], "have": "no.such", "want": WANT}))


def test_find_and_path_and_sources():
    found = _call("find", {"text": "structure"})
    assert any(m["type"] == "structure.pdb.ids" for m in found["matches"])
    route = _call("path", {"have": "protein.query", "want": ["structure.pdb.ids"]})
    assert [s["source"] for s in route["steps"]] == ["uniprot", "pdbe"]
    sources = _call("sources", {})
    assert {s["id"] for s in sources["sources"]} == {"uniprot", "pdbe"}


def _over_stdio(args: list[str], calls: list[tuple[str, dict]], **kwargs) -> tuple[set, list]:
    """Start a server process and talk to it with a real MCP client over stdio; any stray
    stdout line from the server would corrupt the protocol and fail the calls."""
    import sys

    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(command=sys.executable, args=args, **kwargs)

    async def talk() -> tuple[set, list]:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            names = {tool.name for tool in (await session.list_tools()).tools}
            answers = [(await session.call_tool(n, a)).structured_content for n, a in calls]
            return names, answers

    return asyncio.run(asyncio.wait_for(talk(), 60))


def test_the_cli_starts_a_server_an_mcp_client_can_use():
    names, _ = _over_stdio(["-m", "braidworks.core.cli", "mcp", "--only", "ncbi"], [])
    assert names == {"get", "find", "path", "sources"}


def test_a_lookup_over_stdio_keeps_the_protocol_clean():
    from pathlib import Path

    script = (
        "from tests.test_ro_crate import _registry\n"
        "from braidworks.core.mcp_server import build_server\n"
        "build_server(registry_factory=_registry).run('stdio')\n"
    )
    args = {"inputs": ["P1", "AMB"], "have": "protein.query", "want": WANT}
    _, [first, second] = _over_stdio(
        ["-c", script], [("get", args), ("get", args)], cwd=Path(__file__).parent.parent
    )
    assert first["counts"] == second["counts"] == {
        "resolved": 1, "review": 1, "unresolved": 0, "error": 0
    }  # fmt: skip


def test_two_calls_in_a_row_on_one_server():
    server = build_server(registry_factory=_registry)
    args = {"inputs": ["P1"], "have": "protein.query", "want": WANT}
    for _ in range(2):
        result = asyncio.run(server.call_tool("get", args))
        assert result.structured_content["counts"]["resolved"] == 1


def test_long_lists_and_review_are_capped():
    from types import SimpleNamespace

    from braidworks.core.mcp_server import get_answer

    row = {"input": "x", "row": 1, "status": "resolved", "f": list(range(500)), "missing": []}
    item = SimpleNamespace(input="y", row=2, step="s", candidates=[{"index": i} for i in range(9)])
    result = SimpleNamespace(
        export_rows=lambda curies: [row],
        _records=[{"source_row": 1, "strands": {}}],
        want=["f"],
        raw=SimpleNamespace(errors=[]),
        review=[item] * 30,
        references=[],
        summary=lambda: "",
    )
    out = get_answer(result, max_rows=10)
    assert len(out["rows"][0]["values"]["f"]) == 50
    assert out["rows"][0]["list_sizes"]["f"]["returned"] == 50
    assert len(out["review"]) == 20 and out["review_total"] == 30
    assert len(out["review"][0]["candidates"]) == 5 and out["review"][0]["candidates_total"] == 9
    assert out["review"][0]["row"] == 2


def test_sources_also_lists_what_can_be_added(monkeypatch):
    from braidworks.core import sources as manage

    monkeypatch.setattr(manage, "_installed_versions", lambda: {"braidworks-uniprot": "1.0"})
    out = _call("sources", {})
    available = {s["name"]: s for s in out["available"]}
    assert "uniprot" not in available and "pdbe" in available
    assert available["agora"]["add"] == "braidworks sources add agora --accept-licence"
    assert "CC-BY-NC-4.0" in available["agora"]["terms"]
