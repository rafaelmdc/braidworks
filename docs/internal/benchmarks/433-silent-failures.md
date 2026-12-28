# Silent failures: what each tool says when its upstream breaks (#433)

The ToolUniverse audit (Singh et al., "Silent Failures in Agent-Tool Interaction: An
Audit of ToolUniverse", arXiv:2609.26836, NeurIPS 2026 workshops) found 91 cases where
a scientific tool's call looked successful but its answer was incomplete, changed or
missing, and nothing said so. Most were in the API or wrapper layer. This benchmark
breaks the upstream on purpose, in five of the audit's ways, and records what each tool
says.

Tools: Braidworks (this repository, `main` on 2026-12-10), ToolUniverse 1.6.2,
BioServices 1.16.1, gget 0.30.8. Each tool is called the way its documentation shows,
for the same question: four questions on sources that Braidworks shares with at least
one of the others.

## What it shows

- **Braidworks reported all 17 faults it was given.** ToolUniverse reported 7 of 16,
  BioServices 3 of 12, gget 1 of 4. None of the four gave a wrong answer in the final
  run.
- **Every tool reports an upstream error.** The differences are in the faults where the
  response still looks valid: a missing field, a changed schema, an empty result. There
  the other three tools return an empty or partial answer and say nothing, in 21 of 24
  cases.
- **Only Braidworks reads a whole paged list.** For QuickGO it gets all 1,043
  annotations and fails the row when a later page fails. ToolUniverse and BioServices
  return the first page (25 or 100) and say so, so cutting later pages never reaches
  them.
- **How Braidworks reports matters too.** 11 faults came back as an error. 6 came back
  as "unresolved", with the field listed as missing: an empty response, and a field
  missing from UniProt or GTDB. A person sees that the value is missing, but not
  whether the source has no answer or the source changed; a renamed GTDB field reads
  as "not in GTDB". UniProt entries can lack a name, so there "unresolved" is right;
  for GTDB a row without its taxonomy should be an error.
- **The benchmark found a Braidworks bug.** Before #526, a UniProt entry missing its
  recommended name came back with an alias ("Antigen NY-CO-13") as TP53's name and no
  warning: a wrong answer. Now the field is reported missing.

**UniProt: protein name (P04637)**

| Tool | no fault | missing field | list cut part-way | changed schema | upstream error | empty result |
|---|---|---|---|---|---|---|
| Braidworks | complete | reported | – | reported | reported | reported |
| ToolUniverse | complete | reported | – | reported | reported | reported |
| BioServices | complete | **silent** | – | **silent** | reported | **silent** |
| gget | complete | **silent** | – | **silent** | reported | **silent** |

**Reactome: pathways of P04637**

| Tool | no fault | missing field | list cut part-way | changed schema | upstream error | empty result |
|---|---|---|---|---|---|---|
| Braidworks | complete | reported | – | reported | reported | reported |
| ToolUniverse | complete | **silent** | – | **silent** | reported | **silent** |
| BioServices | complete | **silent** | – | **silent** | reported | **silent** |

**QuickGO: GO annotations of P04637**

| Tool | no fault | missing field | list cut part-way | changed schema | upstream error | empty result |
|---|---|---|---|---|---|---|
| Braidworks | complete | reported | reported | reported | reported | reported |
| ToolUniverse | partial (25 of 1043), reported | **silent** | not exercised | **silent** | reported | **silent** |
| BioServices | partial (100 of 1043), reported | **silent** | not exercised | **silent** | reported | **silent** |

**GTDB: taxonomy of Escherichia coli**

| Tool | no fault | missing field | list cut part-way | changed schema | upstream error | empty result |
|---|---|---|---|---|---|---|
| Braidworks | complete | reported | – | reported | reported | reported |
| ToolUniverse | complete | **silent** | – | **silent** | reported | **silent** |

| Tool | Faults applied | Reported | Silent | Wrong | Unaffected |
|---|---|---|---|---|---|
| Braidworks | 17 | 17 | 0 | 0 | 0 |
| ToolUniverse | 16 | 7 | 9 | 0 | 0 |
| BioServices | 12 | 3 | 9 | 0 | 0 |
| gget | 4 | 1 | 3 | 0 | 0 |

Each table has one row per tool that has the question; "–" is a fault the question's
endpoint cannot have (one whole list, with no total to check against). The last table
counts faults applied, not counting "not exercised".

## How it works

1. **Record.** Each tool runs once against the real services. Every request and
   response is stored, one cassette per question. It runs again under each fault, so the
   extra requests a tool makes only when something breaks (a fallback search, the next
   page) are stored too.
2. **Replay with a fault.** Each run is a fresh process. The responses come from the
   cassette through the tool's own HTTP library (`requests` or `httpx`, patched at the
   transport), with one fault applied to the question's upstream; the network is
   blocked. Every tool sees the same broken upstream.
3. **Compare.** The tool's answer is compared with the answer in the recorded upstream
   response, read straight from it, not from any tool.

| Fault | What the upstream returns |
|---|---|
| missing field | the response without the field that holds the answer (UniProt `recommendedName`, Reactome `stId`, QuickGO `goId`, GTDB's taxonomy) |
| list cut part-way | the first page, then HTTP 500 for every later page (QuickGO only: the other questions' endpoints return one whole list, with no total to check against) |
| changed schema | valid JSON in a new shape: a field renamed (`stId` → `stableId`, `goId` → `goTermId`, GTDB's taxonomy field), or an object turned into its value (UniProt's `fullName`) |
| upstream error | HTTP 500 |
| empty result | HTTP 200 with an empty list or object |

| Outcome | Meaning |
|---|---|
| reported | the tool raised, or said something was wrong that it does not say without the fault |
| silent | nothing said, and the answer lacks part or all of what the upstream holds |
| wrong | nothing said, and the answer holds something the upstream does not |
| unaffected | nothing said, and the answer is the same as without the fault |
| not exercised | the tool never made the request the fault breaks (it reads one page only) |

What counts as "said" is listed per tool in `tools/silent_run.py`: for Braidworks a row
status other than resolved, a `missing` field, an error or warning, or a list shorter
than its total; for ToolUniverse an `error`, a status other than success, or its own
completeness fields; for BioServices an exception, an HTTP status returned in place of
data, a logged warning, or paging fields left in the raw response; for gget an exception
or a logged warning. A signal the tool gives on every call (ToolUniverse's "25 of 1,043"
note on QuickGO) is not counted as reporting a fault.

## Caveats

- **Four questions, five faults.** This tests what happens at the tool's edge, not how
  often upstreams break: the audit counts real cases, this counts responses to injected
  ones.
- **BioServices and gget pass on what the upstream sent.** A user who checks the raw
  response can see a field is gone; the tool does not tell them. That is what the
  audit counts as silent.
- **ToolUniverse has improved since the audit.** Its QuickGO tool now reports the
  page it returned out of the total ("instead of silently hiding later pages", its
  source says), and its GTDB tool says when a list may be incomplete.
- **An empty result can be true.** A protein with no pathways gives an empty list. A
  tool cannot tell that from a broken upstream; Braidworks says "unresolved" and names
  the missing field, so the person can tell it apart from a found value.

## Rerun

```bash
uv venv bench/venv
# ToolUniverse 1.6.2 needs xmltodict>=1.0 and BioServices 1.16.1 pins <0.15 (checked
# 2026-12-28, #530): install with xmltodict 1.x overriding BioServices' pin.
echo "xmltodict>=1.0.0" > bench/override.txt
VIRTUAL_ENV=bench/venv uv pip install --override bench/override.txt \
    gget==0.30.8 bioservices==1.16.1 tooluniverse==1.6.2
UV_NO_SYNC=1 uv run python tools/benchmark_silent.py record --python bench/venv/bin/python \
    --cassettes bench/cassettes
UV_NO_SYNC=1 uv run python tools/benchmark_silent.py run --python bench/venv/bin/python \
    --cassettes bench/cassettes --out docs/internal/benchmarks/433-silent-results.json
uv run python tools/benchmark_silent.py table docs/internal/benchmarks/433-silent-results.json
```

The cassettes (about 4 MB) are not committed: recording again gives the services'
current answers, and the questions' answers are checked against those.
