# GMrepo: capability matrix (#463, #474)

Checked 2026-12-25. Calls in [`weavers/gmrepo_weaver/upstream.toml`](../../../../weavers/gmrepo_weaver/upstream.toml).

GMrepo is local data, built by crawling its API. Its documentation page fails (a server
error), so the calls are listed from GMrepo's own
[programmatic-access examples](https://github.com/evolgeniusteam/GMrepoProgrammableAccess):
**14 calls**, 5 used, **2 add**, 5 later, 2 skip.

| Decision | What |
| --- | --- |
| used | the taxon and phenotype catalogues, a taxon's phenotypes and abundances, a phenotype's runs, a run's profile |
| **add** | **the species and genera associated with a phenotype**: a disease's marker taxa, GMrepo's main use |
| later | per-run abundance of one taxon in a phenotype; projects (studies) |
| skip | counts and a second form of a taxon's phenotypes |

Competitors: ToolUniverse has a GMrepo tool group (per its catalog).

Literature: Dai et al. 2022, *GMrepo v2: a curated human gut microbiome database with
special focus on disease markers and cross-dataset comparison*, Nucleic Acids Research
50(D1):D777–D784. doi:10.1093/nar/gkab1019.

## Add list for #474

1. The species and genera associated with a phenotype (`getAssociatedSpeciesByMeshID`,
   `getAssociatedGeneraByMeshID`), linking `disease.mesh.id` to `ncbi.taxon.id`.
