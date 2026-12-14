# Run report (#445): design

**Ground truth:** the approved template, `assets/2026-12-14-run-report-template.dc.html`
(canvas: https://claude.ai/artifact/9ihtBSExTk56EZYaUJwSGo). Its structure, styling and
sentence patterns are what the generator writes; its numbers are an example.

## Intent

After a run, a biologist should see what data was gathered and how, and a paper should
be able to cite it. One self-contained HTML file per run (Markdown optional), off by
default, the same from Python, the CLI and the browser, rebuilt from a saved run with no
network.

## Structure (from the template)

Header (query as title, input, run id, times) · Summary · 1 Query (Table 1 requested
fields) · 2 Run results (Table 2 outcome per input, Table 3 results per step with time,
Figure 1 field completeness, Table 4 warnings) · 3 Data summary (a subsection per field
for the first 8 fields, chosen by value shape; Table "Remaining fields" for the rest) ·
4 Limitations · 5 Provenance (Figure 2 route, sources table, software and settings
table) · 6 Methods text · References · Appendix A results per input (100 per page,
search, status filter) · Appendix B files (CSV, BibTeX, RO-Crate embedded).

Tables and figures are numbered in the order they appear; numbering skips sections
that are empty (no warnings: no warnings table).

## Wording rules

- Every sentence is a fixed pattern filled from the run: counts, names, dates. No
  adjectives or causes the run cannot know.
- Terms are defined where first used (Found / Nothing found / Review).
- The methods text follows the run's state: paused inputs "were left for review";
  after `resume()` with choices, "were assigned by manual choice (Appendix A)".
- Braidworks is cited as software (`braidworks-core` version + repository URL) until a
  paper DOI exists.

## Field views (domain-neutral: by value shape, never by field name)

- **Hierarchy:** a list of objects with `name` (a lineage). Chains where a node has
  the same count as its parent are collapsed, so shared roots disappear; the text
  gives the first level, a table gives the second level with its largest children.
- **Category:** scalar values with at most 20 distinct: counts and % per value.
- **List:** list values: inputs with at least one, median and range per input, the
  3 most frequent members (table of top 10).
- **Number:** min, median, max.
- **Identifier/other:** inputs with a value and distinct values.
- Values whose type has a CURIE prefix (#442) are written as CURIEs and linked through
  `https://bioregistry.io/<curie>`.

## Data it needs

- Outcomes, rows, review items with candidates, truncations, warnings: already on the
  result.
- Per-step counts: `step_outcomes` moves from weaverkit's server into core.
- **Per-step time: new.** The executor records, per capability, the time from its first
  call to its last answer; `ExecutionResult.step_seconds`, persisted, summed on resume.
- Sources, versions, licences, citations, settings: from the RO-Crate builder (#443).

## Entry points

- Python: `result.to_report(path=None, *, fmt="html" | "md")`.
- CLI: `braidworks get ... --report run.html`.
- Browser: a Report button beside Download (`/api/report`).

## Print

Sections start on a new page; search, filters and buttons are hidden; links print
their URL.

## Done when

The oxygen-tolerance case study (#406) ships its report, and a test rebuilds a report
from a saved run with network access blocked.
