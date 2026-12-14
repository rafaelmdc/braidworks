"""Braidworks as an MCP server: tools that keep review status, gaps and citations (#437)."""

from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("mcp")

from braidworks.core.mcp_server import build_server
from tests.test_ro_crate import WANT, _registry


def _call(name: str, arguments: dict) -> dict:
    server = build_server(registry=_registry())
    result = asyncio.run(server.call_tool(name, arguments))
    assert not result.is_error, result.content
    return result.structured_content


def test_lists_its_tools():
    server = build_server(registry=_registry())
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

    server = build_server(registry=_registry())
    with pytest.raises(ToolError, match="Nothing installed accepts `no.such`"):
        asyncio.run(server.call_tool("get", {"inputs": ["P1"], "have": "no.such", "want": WANT}))


def test_find_and_path_and_sources():
    found = _call("find", {"text": "structure"})
    assert any(m["type"] == "structure.pdb.ids" for m in found["matches"])
    route = _call("path", {"have": "protein.query", "want": ["structure.pdb.ids"]})
    assert [s["source"] for s in route["steps"]] == ["uniprot", "pdbe"]
    sources = _call("sources", {})
    assert {s["id"] for s in sources["sources"]} == {"uniprot", "pdbe"}


def test_the_cli_starts_a_server_an_mcp_client_can_use():
    """End to end over stdio: a real MCP client lists the tools of `braidworks mcp`."""
    import sys

    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=sys.executable, args=["-m", "braidworks.core.cli", "mcp", "--only", "example"]
    )

    async def names() -> set[str]:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            return {tool.name for tool in (await session.list_tools()).tools}

    assert asyncio.run(asyncio.wait_for(names(), 60)) == {"get", "find", "path", "sources"}
