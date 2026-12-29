"""Ask a finished weaver for each known-answer input (#398). Runs inside the sandbox.

    python probe.py <queries.json> <observed.json>

`queries.json` holds the weaver id, the output keys and the inputs only. The expected
answers never enter the sandbox: the weaver's code was written by an agent, so it is
run where it cannot read them. Standard library plus braidworks.
"""

from __future__ import annotations

import json
import sys
import traceback


def _plain(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    try:
        return [_plain(v) for v in value]
    except TypeError:
        return str(value)


_STATUS = {"ok": "resolved", "ambiguous": "review", "no_match": "unresolved", "error": "unresolved"}


def _direct(session, weaver_id: str, item: dict, outputs: list[str]) -> dict:
    """Call the weaver's capability that consumes exactly the inputs, bypassing routing.

    The planner routes single-input capabilities only, so a task with two inputs (Ensembl:
    gene.name and gene.organism) has no route even when its weaver does what the task
    asks. Deviation recorded in the protocol (#414).
    """
    from braidworks.core.strand import Strand, StrandSet

    weaver = session.registry.get_weaver(weaver_id)
    caps = [c for c in weaver.MANIFEST.capabilities if c.consumes == frozenset(item)]
    if not caps:
        raise LookupError(f"{weaver_id} has no capability consuming exactly {sorted(item)}")
    cap = caps[0]
    strands = StrandSet.from_strands("probe", [Strand(k, v) for k, v in item.items()])
    # the session's own event loop, so a weaver's clients stay on one loop across inputs
    results = session._runner().run(
        weaver.execute_batch(
            cap.id, [strands], requested_outputs=frozenset(outputs), backend=cap.backends[0]
        )
    )
    result = results[0]
    status = _STATUS[result.status.value]
    if result.status.value == "ok" and result.requires_review:
        status = "review"
    values = {key: None for key in outputs}
    for strand in result.strands:
        if strand.type_id in values:
            values[strand.type_id] = _plain(strand.value)
    candidates = [
        {strand.type_id: _plain(strand.value) for strand in c.strands} for c in result.candidates
    ]
    return {"status": status, "values": values, "candidates": candidates, "routed": "direct"}


def probe(queries: dict, session=None) -> list[dict]:
    """One observation per input: status, the output values, and review candidates."""
    import braidworks as bw
    from braidworks.core.exceptions import NoPathError

    weaver, outputs = queries["weaver"], queries["outputs"]
    owned = session if session is not None else bw.Session(sources=weaver)
    observed = []
    for item in queries["inputs"]:
        try:
            try:
                result = owned.get([item], want=outputs)
            except NoPathError:
                if len(item) < 2:
                    raise
                observed.append(_direct(owned, weaver, item, outputs))
                continue
            row = result.rows[0]
            candidates = [c["values"] for r in result.review for c in r.candidates]
            observed.append(
                {
                    "status": row["status"],
                    "values": {key: _plain(row.get(key)) for key in outputs},
                    "candidates": _plain(candidates),
                }
            )
        except Exception as error:  # noqa: BLE001 - a crash is an observation, not a stop
            observed.append({"status": "crash", "error": f"{type(error).__name__}: {error}"[:500]})
    return observed


def main() -> int:
    with open(sys.argv[1], encoding="utf-8") as handle:
        queries = json.load(handle)
    try:
        observed = probe(queries)
    except Exception:  # noqa: BLE001 - e.g. braidworks or the weaver cannot be imported
        observed = {"broken": traceback.format_exc()[-2000:]}
    with open(sys.argv[2], "w", encoding="utf-8") as handle:
        json.dump(observed, handle, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
