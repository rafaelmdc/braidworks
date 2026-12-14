"""Braidworks as an MCP server, for agents (#437).

A thin adapter over the Python API: ``get`` looks fields up, ``find`` finds field names,
``path`` shows the route a lookup would take, ``sources`` lists what is installed. Each
answer keeps what makes Braidworks safe to rely on: every row's status (matched, needs
review, not matched, error), which fields are missing and why, how many items a list
really has, and the references to cite. Run it with ``braidworks mcp`` (stdio).

Needs the ``mcp`` extra: ``pip install "braidworks[mcp]"``.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from braidworks.core.registry import BraidRegistry

INSTRUCTIONS = (
    "Braidworks looks up biological identifiers and facts across public databases "
    "(NCBI, UniProt, GTDB, BacDive and others), following a route between field types. "
    "Use find to learn field names, path to see how one field leads to another, and get "
    "to fetch values. Read each row's status before using its values: only 'resolved' "
    "rows are answers. 'review' rows matched several candidates and must not be treated "
    "as matched. An empty field with a why_missing reason means the source had nothing, "
    "which is not a failure. Cite the references returned with the data."
)

HOW_TO_READ = {
    "status": (
        "resolved: matched, values are answers. review: several candidates, see 'review', "
        "do not pick one silently. unresolved: no match. error: a source failed."
    ),
    "missing": "Requested fields with no value for that row; why_missing says why.",
    "list_sizes": (
        "For list fields: returned is how many items are in values, total is how many the "
        "source reports (null if unknown), complete is false when the list was cut short."
    ),
    "references": "Cite these sources when using the data; licence says the terms.",
}


def _list_sizes(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    sizes = {}
    for type_id, strand in record.get("strands", {}).items():
        value = strand.get("value")
        if isinstance(value, list) and ("total" in strand or "complete" in strand):
            sizes[type_id] = {
                "returned": len(value),
                "total": strand.get("total"),
                "complete": strand.get("complete", True),
            }
    return sizes


def get_answer(result: Any, *, max_rows: int) -> dict[str, Any]:
    """A compact, agent-sized answer for a :class:`braidworks.Result`."""
    rows = result.export_rows(curies=True)
    records = {record.get("source_row"): record for record in result._records}
    counts = {"resolved": 0, "review": 0, "unresolved": 0, "error": 0}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    shown = []
    for row in rows[:max_rows]:
        entry: dict[str, Any] = {
            "input": row["input"],
            "status": row["status"],
            "values": {t: row.get(t) for t in result.want if row.get(t) not in (None, "", [])},
            "missing": row.get("missing", []),
        }
        if row.get("why_missing"):
            entry["why_missing"] = row["why_missing"]
        sizes = _list_sizes(records.get(row.get("row"), {}))
        if sizes:
            entry["list_sizes"] = sizes
        shown.append(entry)
    errors = Counter(
        (error.message or "no message")[:200] for error in result.raw.errors if not error.recovered
    )
    return {
        "summary": result.summary(),
        "counts": counts,
        "rows": shown,
        "rows_total": len(rows),
        "truncated": len(rows) > len(shown),
        "review": [
            {"input": item.input, "step": item.step, "candidates": item.candidates}
            for item in result.review
        ],
        "errors": [{"message": m, "count": c} for m, c in errors.most_common(10)],
        "references": [
            {"source": ref.weaver_id, "licence": ref.license, "cite": ref.render()}
            for ref in result.references
        ],
        "how_to_read": HOW_TO_READ,
    }


def build_server(
    *, registry: BraidRegistry | None = None, backend: str = "local_first"
) -> MCPServer:
    """The MCP server, over the installed sources (or ``registry``)."""
    from mcp.server.mcpserver import MCPServer

    import braidworks as bw
    from braidworks.core.excel_output import braidworks_version

    server = MCPServer(
        name="braidworks",
        title="Braidworks",
        instructions=INSTRUCTIONS,
        version=braidworks_version(),
        website_url="https://github.com/rafaelmdc/braidworks",
    )

    def session() -> bw.Session:
        return bw.Session(registry=registry, backend=backend)

    async def answer(work: Any) -> dict[str, Any]:
        """Run ``work`` off the event loop; a bad request becomes a clear tool error."""
        from mcp.server.mcpserver.exceptions import ToolError

        from braidworks.core.exceptions import BraidworksError

        try:
            return await asyncio.to_thread(work)
        except (BraidworksError, ValueError, KeyError) as exc:
            raise ToolError(str(exc)) from exc

    @server.tool(
        name="get",
        description=(
            "Look up the requested fields for each input. 'inputs' are values of the "
            "field type 'have' (e.g. organism names with have='organism.name'); 'want' "
            "lists field types to return (use find to discover them). Returns one row per "
            "input with its status, values (identifiers as CURIEs), missing fields and why, "
            "list sizes, items needing review with their candidates, errors and references."
        ),
    )
    async def get(
        inputs: list[str], have: str, want: list[str], max_rows: int = 100
    ) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            with session() as s:
                result = s.get(inputs, have=have, want=want)
                return get_answer(result, max_rows=max(1, max_rows))

        return await answer(run)

    @server.tool(
        name="find",
        description=(
            "Find field types by name or meaning, e.g. 'oxygen tolerance' or 'pdb "
            "structures'. Returns each matching type with its description, the sources "
            "that provide it and the inputs it can be reached from."
        ),
    )
    async def find(text: str, limit: int = 10) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            with session() as s:
                matches = s.find(text, limit=limit).to_json()
            return {
                "matches": [
                    {
                        "type": m["type_id"],
                        "description": m["description"],
                        "sources": m["sources"],
                        "reachable_from": m["inputs"],
                    }
                    for m in matches
                ]
            }

        return await answer(run)

    @server.tool(
        name="path",
        description=(
            "Show the route Braidworks would take from the field type 'have' to the "
            "field types in 'want', step by step, without fetching anything."
        ),
    )
    async def path(have: str, want: list[str]) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            with session() as s:
                braid = s.path(have, want)
            return {
                "steps": [
                    {
                        "source": step.weaver_id,
                        "capability": step.capability_id,
                        "from": sorted(step.input_types),
                        "to": sorted(step.output_types),
                    }
                    for step in braid.steps
                ]
            }

        return await answer(run)

    @server.tool(
        name="sources",
        description="List the installed sources with their version and whether they are ready.",
    )
    async def sources() -> dict[str, Any]:
        def run() -> dict[str, Any]:
            with session() as s:
                found = s.sources()
            return {
                "sources": [
                    {
                        "id": x["source"],
                        "title": x.get("title", ""),
                        "version": x.get("version", ""),
                        "status": x.get("status", ""),
                        "needs_setup": x.get("needs_setup", []),
                    }
                    for x in found
                ]
            }

        return await answer(run)

    return server


def main(*, only: list[str] | None = None, backend: str = "local_first") -> None:
    """Run the server over stdio (``braidworks mcp``)."""
    registry = None
    if only:
        from braidworks.core.discovery import build_registry_from_entry_points

        registry = build_registry_from_entry_points(only=frozenset(only))
    build_server(registry=registry, backend=backend).run("stdio")
