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


def probe(queries: dict, session=None) -> list[dict]:
    """One observation per input: status, the output values, and review candidates."""
    import braidworks as bw

    weaver, outputs = queries["weaver"], queries["outputs"]
    observed = []
    for item in queries["inputs"]:
        try:
            if session is None:
                result = bw.get([item], want=outputs, sources=weaver)
            else:
                result = session.get([item], want=outputs)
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
