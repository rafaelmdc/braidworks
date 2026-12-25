# Disbiome: capability matrix (#463, #473)

Checked 2026-12-25. Calls in [`weavers/disbiome_weaver/upstream.toml`](../../../../weavers/disbiome_weaver/upstream.toml).

Disbiome is local data, built by crawling its API (`braidworks setup disbiome`). The crawl
reads all four of its tables in full (experiments, diseases, organisms, publications);
the two vocabulary tables (samples, methods) are already named in the experiment rows.
**6 calls**: 4 used, 2 skip. **No add**: every Disbiome record is already in the database.

Competitors: ToolUniverse has a Disbiome tool group (per its catalog).

Literature: Janssens et al. 2018, *Disbiome database: linking the microbiome to disease*,
BMC Microbiology 18 (2018). doi:10.1186/s12866-018-1197-5.

## Add list for #473

None.
