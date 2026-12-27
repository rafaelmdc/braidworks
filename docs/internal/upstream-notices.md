# Where providers announce changes (#458)

The weekly upstream watch (`.github/workflows/live.yml`) notices most changes by itself.
This page lists where each provider announces them in advance. Pages checked 2026-12-19.

**Watched by:** *automatic* means the weekly watch reads that signal. *nobody yet* means a
person has to subscribe; put your name there when you do.

| Provider | Sources | Where it announces | Watched by |
| --- | --- | --- | --- |
| NCBI Datasets | ncbi | [Release notes feed](https://github.com/ncbi/datasets/releases.atom), [NCBI Insights feed](https://ncbiinsights.ncbi.nlm.nih.gov/feed/) | nobody yet; API version and definition automatic |
| NCBI Taxonomy | ncbi (local) | the dump itself, republished daily | automatic |
| UniProt | uniprot | [Forthcoming changes](https://www.uniprot.org/help/forthcoming-changes), [release notes](https://www.uniprot.org/release-notes) | nobody yet; release and API definition automatic |
| EMBL-EBI | pdbe, quickgo, alphafold | [EMBL-EBI news](https://www.ebi.ac.uk/about/news/), [PDBe news](https://www.ebi.ac.uk/pdbe/news) | nobody yet; AlphaFold's API definition automatic |
| Reactome | reactome | [News](https://reactome.org/about/news) | nobody yet; release and API definition automatic |
| GTDB | gtdb | [Forum](https://forum.gtdb.ecogenomic.org/) | nobody yet; release, API version and definition automatic |
| STRING | string | no notice page found | release automatic |
| MONDO | mondo (local) | [Releases feed](https://github.com/monarch-initiative/mondo/releases.atom) | release automatic |
| FAPROTAX | faprotax (bundled) | its download page | automatic |
| BacDive | bacdive | [News](https://bacdive.dsmz.de/news) | nobody yet |
| Wikimedia | wikidata, wikipedia | [mediawiki-api-announce](https://lists.wikimedia.org/postorius/lists/mediawiki-api-announce.lists.wikimedia.org/) | nobody yet; pageview months automatic |
| AGORA2, Disbiome, GMrepo | agora, disbiome, gmrepo (local) | publish no releases we can read | nobody |

## Listing Braidworks on providers' pages (owner to submit)

Several providers list third-party tools, which also puts the maintainer on their list
for advance notice of API changes. Submitting is the owner's, in their name. Draft text:

> **Braidworks** (https://github.com/rafaelmdc/braidworks) connects biological databases
> in one query: give it the identifiers you have and the fields you need, and it finds a
> route through UniProt, PDBe, QuickGO, Reactome and others, recording where every value
> came from. Python, command line and browser; open source.

Where to submit: EMBL-EBI's [support and feedback page](https://www.ebi.ac.uk/about/contact/support/)
covers PDBe, QuickGO and AlphaFold. For UniProt and Reactome, use the contact link on
each site; neither page could be confirmed from here (checked 2026-12-23).

## Problems found at providers (owner to report)

Found during the capability audit (#463). Nothing in Braidworks depends on a fix; each is
worked around. Reporting is the owner's, in their name. Draft text follows each.

| Provider | Problem (checked) | Our workaround |
| --- | --- | --- |
| GMrepo | `https://gmrepo.humangut.info/api` answers a Django debug page (status 500, "TemplateDoesNotExist"), which shows server file paths and software versions (2026-12-25) | calls listed from GMrepo's access examples on GitHub |
| QuickGO | `https://www.ebi.ac.uk/QuickGO/services/annotation/api.json` is empty, so the annotation calls cannot be read from a definition (2026-12-24) | annotation calls listed by hand in `upstream.toml` |

GMrepo, by email to the contact on its site (send privately, not as a public issue: the
page exposes server details):

> The page https://gmrepo.humangut.info/api returns a Django debug error page
> (TemplateDoesNotExist: index.html), which shows the server's file paths and software versions.
> Django's `DEBUG` setting appears to be on in production. Separately,
> `getAssociatedSpeciesByMeshID/` and `getAssociatedGeneraByMeshID/` answer an empty body
> for every phenotype we tried (e.g. D006262, D003093), while the other calls work.

QuickGO, through EMBL-EBI's support page:

> The OpenAPI definition at https://www.ebi.ac.uk/QuickGO/services/annotation/api.json
> comes back empty, while the ontology and geneproduct definitions are complete. Could
> the annotation definition be restored?
