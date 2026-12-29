"""Which release each experiment source serves now, against the one its answers came from.

    python tools/ablation/releases.py

Run before every step of the full run (#414). A source whose release moved is printed as
MOVED, and the step does not start: its known answers may no longer be the truth. Found
the hard way at run 13, when Open Targets moved to a new endpoint and release 26.12
(deviation 2).
"""

from __future__ import annotations

import json
import sys
import urllib.request

AGENT = {"User-Agent": "braidworks-ablation-release-check"}

# The release each answer file was built from. Download sources are pinned in their task
# (BugSigDB to an export commit) or re-checked after the last run (ClinVar weekly files,
# protocol "Known answers"), so they are not checked here.
EXPECTED = {
    "ensembl": "116",
    "chembl": "ChEMBL_37",
    "interpro": "111.0",
    "opentargets": "26.12",
    "mgnify": "v1",
}


def _get(url: str, data: dict | None = None) -> dict:
    body = json.dumps(data).encode() if data is not None else None
    headers = dict(AGENT, **({"Content-Type": "application/json"} if body else {}))
    with urllib.request.urlopen(
        urllib.request.Request(url, data=body, headers=headers), timeout=90
    ) as r:
        return json.loads(r.read())


def current() -> dict[str, str]:
    found = {}
    checks = {
        "ensembl": lambda: str(
            _get("https://rest.ensembl.org/info/data?content-type=application/json")["releases"][0]
        ),
        "chembl": lambda: _get("https://www.ebi.ac.uk/chembl/api/data/status.json")[
            "chembl_db_version"
        ],
        "interpro": lambda: _get("https://www.ebi.ac.uk/interpro/api/")["databases"]["interpro"][
            "version"
        ],
        "opentargets": lambda: "{year}.{month}".format(
            **_get(
                "https://api.platform.opentargets.org/graphql",
                {"query": "{ meta { dataVersion { year month } } }"},
            )["data"]["meta"]["dataVersion"]
        ),
        "mgnify": lambda: (
            "v1"
            if _get("https://www.ebi.ac.uk/metagenomics/api/v1/biomes?page_size=1").get("data")
            is not None
            else "v1 unreachable"
        ),
    }
    for name, check in checks.items():
        try:
            found[name] = check()
        except Exception as error:  # noqa: BLE001 - an unreachable source is a finding
            found[name] = f"unreachable ({type(error).__name__})"
    return found


def moved(found: dict[str, str]) -> dict[str, tuple[str, str]]:
    return {k: (EXPECTED[k], v) for k, v in found.items() if v != EXPECTED[k]}


def main() -> int:
    found = current()
    changes = moved(found)
    for name, release in found.items():
        mark = "MOVED" if name in changes else "ok"
        print(f"{mark:5} {name:12} {release}  (answers: {EXPECTED[name]})")
    return 1 if changes else 0


if __name__ == "__main__":
    sys.exit(main())
