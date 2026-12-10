# Gold standard: organism names as published (#404)

The [synthetic benchmark (#403)](403-names.md) draws names from NCBI and derives messy
variants. This set takes names as researchers wrote them in papers, so the mix of
problems is the real one.

[404-names-gold.json](404-names-gold.json) holds 1,581 organism names with the right
NCBI taxon for each.

## Where the names come from

[Disbiome](https://disbiome.ugent.be) (Janssens et al. 2018, *BMC Microbiology* 18:225,
[doi:10.1186/s12866-018-1197-5](https://doi.org/10.1186/s12866-018-1197-5)) records
microbe–disease associations from 1,179 published studies. Its organism table keeps the
name as each paper gave it, with an NCBI taxon id chosen by Disbiome's curators. All
1,584 organisms in the Disbiome build of 2026-12-09 were used; none were sampled out.

## How each answer was checked

- **1,430 names** are NCBI's own name (scientific name, synonym, common or equivalent
  name) for exactly the taxon the curators chose, in the NCBI taxonomy dump of
  2026-11-05. These are taken as checked.
- **151 names** are not, and each was decided by hand. The decision and the reason are
  in [404-names-review.tsv](404-names-review.tsv), one row per name. The build fails if
  a name has neither.
- **3 names** are excluded because their meaning could not be confirmed (listed in the
  gold file under `excluded`).

The curators' id was wrong for 50 of the 151: 47 point to another taxon and 3 give a
taxon for a group label. Most are genus names given the placeholder species "*X* sp." instead of the genus (*Lactobacillus* → 1591
"*Lactobacillus* sp." instead of 1578), plus a few clear errors (*Mycobacterium phlei*
was given the id of *Ralstonia pickettii*). In those rows the expected answer is the
taxon NCBI gives the name, and the note gives the curators' id.

Group and cluster labels (*Clostridium* cluster XIVa, *Bacteroides fragilis* group,
Gp21) have no NCBI taxon, so the right result is no answer (`no_match`). This applies
even where the curators gave the genus.

## Groups

| Group | n | What it is |
|---|---|---|
| exact | 1,249 | NCBI's scientific name, as written |
| synonym | 187 | a name NCBI lists for the taxon: an older name, a common name |
| outdated name | 55 | a former name NCBI lists only with its authority (`Bacteroides vulgatus Eggerth and Gagnon 1933`), or not at all |
| homonym | 29 | a name NCBI gives to more than one taxon; expected is the one the study meant |
| typo | 23 | a misspelling (`Bacteriodes uniformis`, `Streptococcus thermophiles`) |
| group label | 19 | a 16S cluster or informal group; expected is no answer |
| formatting | 13 | a case or spacing variant (`prevotella shahii`) |
| *incertae sedis* | 3 | "X incertae sedis" where NCBI has no such taxon; expected is the parent taxon the curators gave |
| informal | 2 | a plural (`Lactobacilli`) or a SILVA label (`Escherichia-Shigella`) |
| abbreviation | 1 | `CMV`: cytomegalovirus here, cucumber mosaic virus in NCBI |

For a homonym or an abbreviation, the expected answer is the taxon the study meant.
A system that flags the name for review has not answered it, and one that picks the
other taxon has answered it wrongly.

## Caveats

- Braidworks wraps Disbiome, but this set tests only name resolution through NCBI.
  Nothing from Disbiome is used to resolve names.
- The set is mostly exact names (79%), as in Disbiome. Report results per group, not
  only overall.
- Hand decisions were made by one person, using the NCBI dump and the taxonomic
  literature. Each has a note so it can be checked.

## Rebuild it

Needs the local NCBI and Disbiome databases (see
[choose sources](../../how-to/choose-sources.md)).

```bash
UV_NO_SYNC=1 uv run python tools/benchmark_names.py gold-real \
  --out docs/internal/benchmarks/404-names-gold.json
```
