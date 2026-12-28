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
from collections.abc import Callable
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

LIST_ITEMS = 50  # items kept per list field; list_sizes gives the real size
REVIEW_ITEMS = 20  # review items in one answer
CANDIDATES = 5  # candidates kept per review item
FIND_LIMIT = 50

HOW_TO_READ = {
    "status": (
        "resolved: matched, values are answers, but check 'missing': some fields can still "
        "be empty. review: several candidates, see 'review' (joined by row), do not pick "
        "one silently. unresolved: no match. error: a source failed."
    ),
    "missing": "Requested fields with no value for that row; why_missing says why.",
    "list_sizes": (
        f"For list fields: returned is how many items are in values (at most {LIST_ITEMS} "
        "here), total is how many the source reports (null if unknown), complete is false "
        "when the list is shorter than the total."
    ),
    "references": "Cite these sources when using the data; licence says the terms.",
    "sources": (
        "Which backend of each source answered the row (local copy or api), and why it "
        "fell back when the local copy did not answer."
    ),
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


def _row_entry(row: dict[str, Any], want: list[str], record: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    sizes = _list_sizes(record)
    for type_id in want:
        value = row.get(type_id)
        if value in (None, "", []):
            continue
        if isinstance(value, list) and len(value) > LIST_ITEMS:
            known = sizes.get(type_id, {})
            sizes[type_id] = {
                "returned": LIST_ITEMS,
                "total": known.get("total") or len(value),
                "complete": False,
            }
            value = value[:LIST_ITEMS]
        values[type_id] = value
    entry: dict[str, Any] = {
        "input": row["input"],
        "row": row.get("row"),
        "status": row["status"],
        "values": values,
        "missing": row.get("missing", []),
    }
    if row.get("why_missing"):
        entry["why_missing"] = row["why_missing"]
    if row.get("sources"):
        entry["sources"] = row["sources"]
    if sizes:
        entry["list_sizes"] = sizes
    return entry


def get_answer(result: Any, *, max_rows: int) -> dict[str, Any]:
    """A compact, agent-sized answer for a :class:`braidworks.Result`: rows, lists and
    review items are capped, and each cap says how much it left out."""
    rows = result.export_rows(curies=True)
    records = {record.get("source_row"): record for record in result._records}
    counts = {"resolved": 0, "review": 0, "unresolved": 0, "error": 0}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    errors = Counter(
        (error.message or "no message")[:200] for error in result.raw.errors if not error.recovered
    )
    review = list(result.review)
    return {
        "summary": result.summary(),
        "counts": counts,
        "rows": [
            _row_entry(row, list(result.want), records.get(row.get("row"), {}))
            for row in rows[:max_rows]
        ],
        "rows_total": len(rows),
        "truncated": len(rows) > max_rows,
        "review": [
            {
                "input": item.input,
                "row": item.row,
                "step": item.step,
                "candidates": item.candidates[:CANDIDATES],
                "candidates_total": len(item.candidates),
            }
            for item in review[:REVIEW_ITEMS]
        ],
        "review_total": len(review),
        "errors": [{"message": m, "count": c} for m, c in errors.most_common(10)],
        "references": [
            {"source": ref.weaver_id, "licence": ref.license, "cite": ref.render()}
            for ref in result.references
        ],
        "how_to_read": HOW_TO_READ,
    }


def build_server(
    *,
    sources: list[str] | None = None,
    registry_factory: Callable[[], BraidRegistry] | None = None,
    backend: str = "local_first",
) -> MCPServer:
    """The MCP server over the installed sources (``sources`` limits them).

    Each tool call opens its own session with a fresh set of sources and closes it, so a
    call never reuses sources a previous call closed. ``registry_factory`` builds that
    set instead of discovery (tests, embedding).
    """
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
        registry = registry_factory() if registry_factory is not None else None
        return bw.Session(sources=sources, registry=registry, backend=backend)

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
                matches = s.find(text, limit=min(max(limit, 1), FIND_LIMIT)).to_json()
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
        description=(
            "List the installed sources with their version and whether they are ready, and "
            "the published sources that can be added (with the command a person runs to add one)."
        ),
    )
    async def list_sources() -> dict[str, Any]:
        def run() -> dict[str, Any]:
            from braidworks.core import sources as manage

            with session() as s:
                found = s.sources()
            available = [
                {
                    "name": x.name,
                    "title": x.title,
                    "terms": x.terms,
                    "local_data": x.local_data,
                    "add": f"braidworks sources add {x.name}"
                    + (" --accept-licence" if x.needs_acceptance else ""),
                }
                for x in manage.available()
            ]
            return {
                "available": available,
                "sources": [
                    {
                        "id": x["source"],
                        "title": x.get("title", ""),
                        "version": x.get("version", ""),
                        "status": x.get("status", ""),
                        "needs_setup": x.get("needs_setup", []),
                    }
                    for x in found
                ],
            }

        return await answer(run)

    return server


def main(*, only: list[str] | None = None, backend: str = "local_first") -> None:
    """Run the server over stdio (``braidworks mcp``)."""
    build_server(sources=only, backend=backend).run("stdio")
