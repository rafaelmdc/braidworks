# Braidworks next to related tools (#408)

How Braidworks differs from the tools a reviewer will name first. Each cell was checked
against the tool's paper and its current documentation on 2026-12-10. Nothing here
comes from running the other tools: a cell says what the paper or docs state.

✓ yes · ◐ partly · ✗ no · ? the paper and docs don't say

## The table

| | Braidworks | BioThings Explorer | TogoID | gget | BioServices | biomaRt | ToolUniverse | BioMCP |
|---|---|---|---|---|---|---|---|---|
| **Kind** | query engine | query engine | ID converter | query modules | service wrappers | query client | agent tools | agent tools |
| **Sources** | 16 | 34 APIs (2023) | 119 datasets | 21 modules | about 40 services | Ensembl marts and a few other BioMarts | 2,700+ tools | 72 sources |
| **Route planning** | ✓ plans the path between keys | ✓ plans multi-hop paths | ◐ the web app lists routes; the API needs the route spelled out | ✗ one module per database | ✗ the user's code combines services | ✗ one mart at a time | ◐ the agent or a hand-written compose tool chains tools | ◐ suggests next commands; the agent runs each |
| **Local backends** | ✓ 9 of 16 sources run from local data | ◐ self-hosted, but every query calls the remote APIs | ◐ the link tables can be built locally | ◐ a few modules (MUSCLE, ELM, DIAMOND) | ✗ a response cache only | ✗ a result cache only | ◐ local Python tools and a result cache; no local copies of source data | ◐ local bundles for some sources (cBioPortal studies, GTR, DDInter) |
| **Provenance and citations** | ✓ each value names its source; each run lists the citations to give, and can be exported as a validated RO-Crate (Process Run Crate 0.6, #443) | ◐ edges carry a source term (infores) | ◐ each step shows the dataset pair and its relation | ◐ each module's page lists its citations; `gget ref` records the Ensembl release | ✗ raw service responses | ◐ the mart shows the Ensembl release, the rows don't | ? | ✓ each record says which source produced it |
| **Ambiguity review** | ✓ a name matching several entries returns all candidates for a person to choose | ✗ takes identifiers | ◐ names for ChEBI, MONDO and NCBI Gene return candidates; organism names are not accepted | ✗ `gget search` returns every gene that matches | ✗ | ✗ picks the reference strain with a warning (homologues) | ? | ◐ `discover` maps names to concepts; candidates for review not stated |
| **Microbial sources** | ✓ NCBI Taxonomy, GTDB, BacDive, Disbiome, GMrepo, FAPROTAX, AGORA | ? none named | ◐ NCBI Taxonomy only | ◐ viruses only; `gget ref` excludes bacteria | ◐ general sources that include microbes (KEGG, ENA); none for microbes | ✗ no BioMart for Ensembl Bacteria | ✓ BacDive, Disbiome, GMrepo, GTDB (tools in 1.6.2; its online source list omits them) | ✗ none |
| **Interface** | Python, CLI, browser app, MCP (#437) | REST (TRAPI), web | web, REST | Python, CLI; R through reticulate | Python, CLI | R | Python, MCP, CLI, HTTP | MCP, CLI |
| **Standard identifiers** | ✓ each identifier key has its Bioregistry prefix (Biolink form) and Biolink class, checked in CI; results can be written as CURIEs; 6 keys with no registered prefix are listed with reasons (#442) | ✓ Biolink types and CURIEs | ◐ identifiers.org URIs in its RDF; its own ontology for relations | ? | ? | ? | ? | ? native ids (PMID, NCT, MONDO) |
| **Reports incomplete results** | ✓ lists carry their full size ("25 of 321"); fields not found are listed per input; each input has a status. Reported 17 of 17 injected upstream faults (#433) | ◐ more than 1,000 input ids: "the rest will be omitted" | ◐ a `limit` parameter; the `full` report includes ids not converted | ◐ a warning when Open Targets results are cut; missing values come back empty. Reported 1 of 4 injected faults (#433) | ◐ HTTP errors are raised; truncation not reported. Reported 3 of 12 injected faults (#433) | ✗ ids with no mapping are left out of the result | ◐ HTTP errors and its own page totals; reported 7 of 16 injected faults, silent on the rest (#433) | ✓ `complete: false`, a status per section, the upstream total |
| **Can pin a data snapshot** | ◐ local data stays at the release you installed; a saved run records each source's version and won't continue if one changed; a remote API can't be pinned | ◐ pins an API's description, not its data | ✗ updated weekly in place | ◐ an Ensembl release for `gget ref` and `gget search` | ✗ | ✓ an Ensembl archive release | ✗ caches results; doesn't pin data | ◐ an endpoint version where the source has one (gnomAD r4) |
| **Detects upstream changes** | ✓ tests every source live each week and logs the result (#436); checks answers against a pinned set (#407) | ◐ SmartAPI checks each API is up | ◐ rebuilds when a source file changes; checks the new file's size | ✓ tests each module twice a week | ◐ tests per service; how often is not stated | ? | ◐ a `tu test` command; scheduled live runs not stated | ◐ a health command and live checks run by hand |
| **Cost of adding a source** | a spec file, a generated package, and two functions per backend: a median of 160 lines by hand for a first version (#434) | a SmartAPI description with x-bte annotations, no code | a config file and a script or SPARQL query, by pull request | a Python module written by hand | a Python class written by hand | any BioMart server through `useMart`; nothing else | a JSON spec or a Python class; it can also generate one from a description | Rust, by the maintainers; no outside pull requests |

## What it shows

- **Only Braidworks puts a name with several matches in front of a person.** TogoID
  now does this for three datasets (since its 2025 paper), but not for organisms.
  The others either take identifiers or return every match.
- **Few tools cover microbes.** ToolUniverse wraps four of Braidworks' seven microbial
  sources (BacDive, Disbiome, GMrepo, GTDB), each as separate tools an agent calls in
  turn. Braidworks adds NCBI Taxonomy names, FAPROTAX and AGORA, and plans the route
  between them. TogoID has NCBI Taxonomy; the other five have no source for strains,
  microbiomes or microbial traits.
- **Route planning is BioThings Explorer's strength too.** It plans over many more
  sources (34 APIs) through a shared model (Biolink), with every query going to the
  remote APIs. Braidworks plans over fewer sources and can run most of them offline.
- **Reporting incomplete results is rare.** Only BioMCP reports it as fully as
  Braidworks. biomaRt drops ids it can't map, and BioThings Explorer drops inputs past
  1,000. With faults injected into the upstream (#433), Braidworks reported all 17;
  ToolUniverse, BioServices and gget reported HTTP errors but, when the response
  still looked valid (a field missing or renamed, an empty result), said nothing in 21
  of 24 cases.
- **A source is cheap to add.** A first version took a median of 160 lines written by
  hand, the rest generated from its spec; six sources were added in one evening
  (#434). Keeping them working cost more: a median of 734 lines each today.
- **Agent tools have the most sources.** ToolUniverse lists 2,700+ tools, BioMCP 72
  sources. Neither plans routes between identifiers; the agent chains the calls.
- **Braidworks doesn't yet use standard identifiers.** BioThings Explorer uses Biolink
  types and CURIEs; Braidworks will add Bioregistry prefixes and Biolink types in #442.

## Where the evidence is

ToolUniverse's tool list was read from its installed package (`tooluniverse/data/*.json`),
since its online source list is out of date. Versions checked: gget 0.30.8 (2026-06-28), BioServices 1.16.1 (2026-11-23), biomaRt
2.70.7 (Bioconductor 3.24), ToolUniverse 1.6.2 (2026-12-10), BioMCP 0.9.3 (2026-10-17).
BioThings Explorer has no releases; its `main` branch was read. TogoID's dataset count
is from its API (`/config/dataset`) on 2026-12-10.

| Tool | Paper | Documentation read |
|---|---|---|
| BioThings Explorer | Callaghan J et al. BioThings Explorer: a query engine for a federated knowledge graph of biomedical APIs. *Bioinformatics* 39(9):btad570 (2023). doi:10.1093/bioinformatics/btad570 | [README](https://github.com/biothings/biothings_explorer), [USAGE](https://github.com/biothings/biothings_explorer/blob/main/docs/USAGE.md), [writing x-bte](https://github.com/biothings/biothings_explorer/blob/main/docs/README-writing-x-bte.md), [x-bte reference](https://x-bte-extension.readthedocs.io/en/latest/) |
| TogoID | Ikeda S et al. TogoID: an exploratory ID converter to bridge biological datasets. *Bioinformatics* 38(17):4194–4199 (2022). Ikeda S et al. Expanding the concept of ID conversion in TogoID by introducing multi-semantic and label features. *J Biomed Semantics* 16 (2025). doi:10.1186/s13326-024-00322-1 | [togoid-config](https://github.com/togoid/togoid-config), [API dataset list](https://api.togoid.dbcls.jp/config/dataset), [its label dictionaries](https://pubdictionaries.org/users/togoid) |
| gget | Luebbert L, Pachter L. Efficient querying of genomic reference databases with gget. *Bioinformatics* 39(1):btac836 (2023). doi:10.1093/bioinformatics/btac836 | [manual](https://scverse.org/gget), [releases](https://github.com/scverse/gget/releases) |
| BioServices | Cokelaer T et al. BioServices: a common Python package to access biological Web Services programmatically. *Bioinformatics* 29(24):3241–3242 (2013). doi:10.1093/bioinformatics/btt547 | [docs](https://bioservices.readthedocs.io/en/latest/), [developer guide](https://bioservices.readthedocs.io/en/latest/developers.html), [releases](https://github.com/cokelaer/bioservices/releases) |
| biomaRt | Durinck S et al. Mapping identifiers for the integration of genomic datasets with the R/Bioconductor package biomaRt. *Nat Protoc* 4:1184–1191 (2009). Paywalled; not read. | [Bioconductor page](https://bioconductor.org/packages/release/bioc/html/biomaRt.html), [Ensembl vignette](https://bioconductor.org/packages/release/bioc/vignettes/biomaRt/inst/doc/accessing_ensembl.html), [other marts](https://bioconductor.org/packages/release/bioc/vignettes/biomaRt/inst/doc/accessing_other_marts.html) |
| ToolUniverse | Gao S et al. Democratizing AI scientists using ToolUniverse. arXiv:2509.23426 (2025, v3 2026) | [README](https://github.com/mims-harvard/ToolUniverse), [docs](https://zitniklab.hms.harvard.edu/ToolUniverse/), [adding tools](https://zitniklab.hms.harvard.edu/ToolUniverse/expand_tooluniverse/index.html), [data sources](https://zitniklab.hms.harvard.edu/ToolUniverse/reference/data_sources.html) |
| BioMCP | none; software citation (CITATION.cff, v0.9.4) | [README](https://github.com/genomoncology/biomcp), [docs](https://biomcp.org/), [data sources](https://biomcp.org/reference/data-sources/), [source versioning](https://biomcp.org/reference/source-versioning/) |

## Before the paper

- Recheck the table against the versions current at submission.
- The "?" cells are things the docs don't say. Running the tool would settle some of
  them, as #433 did for incomplete results.
