# Standard identifiers

Braidworks keeps its own key names (`ncbi.taxon.id`, `protein.uniprot.accession`), and
says for each identifier key which registered identifier space it holds and what kind of
thing it identifies. That lets results be written as CURIEs, the `prefix:id` form that
the ontologies, Biolink, Translator and BioThings tools exchange:

| Key | Value | As a CURIE |
|---|---|---|
| `ncbi.taxon.id` | `9606` | `NCBITaxon:9606` |
| `protein.uniprot.accession` | `P04637` | `UniProtKB:P04637` |
| `gene.ncbi.id` | `7157` | `NCBIGene:7157` |
| `go.term` | `GO:0006915` | `GO:0006915` (already has its prefix) |

## The rule

- **Prefix.** The Biolink model's prefix when Biolink has one for the identifier space;
  otherwise Bioregistry's preferred prefix. So `NCBITaxon`, `UniProtKB`, `NCBIGene`,
  `GO`, `MONDO`, `REACT`; and `gtdb`, `pdb`, `refseq`, `bacdive`, `ncbi.assembly` where
  Biolink has none.
- **Category.** A Biolink class, such as `biolink:Gene` or `biolink:OrganismTaxon`, when
  one fits.
- **Text** keys (`organism.name`, `gene.symbol`, `disease.name` …) are names or free
  text and are never prefixed. Structured values (lineages, records, counts) are not
  identifiers either.

The [key index](keys-index.md) shows every key's prefix and class. The table lives in
`weaverkit/src/weaverkit/keys.py` (`KEY_STANDARDS`); a test checks each prefix against
Bioregistry (registered, not retired, in the Biolink form when Biolink has one) and each
class against the Biolink model, so a typo or a retired prefix fails CI.

## Writing CURIEs

CURIEs are off unless you ask for them; what you typed (the `input` column) is never
changed, and a value that already carries its prefix is left as it is.

- Python: `result.to_csv(curies=True)`, and the same option on `to_pandas`, `to_json`,
  `to_excel` and `save`. `result.rows` keeps the plain values.
- Command line: `braidworks get ... --curies`.
- Browser: tick **IDs as CURIEs** next to the downloads; the table on screen follows it.

GTDB species names contain a space (`s__Escherichia coli`), so their CURIEs do too
(`gtdb:s__Escherichia coli`); quote them where a tool splits on spaces.

STRING ids keep STRING's own form, taxon and protein (`string:9606.ENSP00000269305`).
Bioregistry's pattern for the `string` prefix describes UniProt-style accessions
instead, so a validator that checks values against that pattern will reject them; the
ids are correct.

The Sources sheet or file lists each column's prefix and class, so a shared file says
how to read its identifiers. `braidworks keys` prints them too, with the reason when a
key has no registered prefix.

## Keys with no registered prefix

| Key | Why |
|---|---|
| `culture.collection.id` | Values span many culture collections (DSM, ATCC, JCM ...), each with its own prefix, so one key cannot name one. |
| `disease.disbiome.id` | Disbiome's disease ids are internal to Disbiome and not registered. |
| `eggnog.group` | Bioregistry marks eggNOG's prefix as deprecated and names no replacement. |
| `microbe.agora.reconstruction_id` | AGORA reconstructions have no registered identifier space. |
| `structure.alphafold.entry_id` | Bioregistry has no AlphaFold DB prefix yet; a candidate to propose. |
| `structure.alphafold.model_id` | Bioregistry has no AlphaFold DB prefix yet; a candidate to propose. |

AlphaFold DB entries are a candidate to propose to Bioregistry. A source added outside
this repository declares its own keys' standards in its spec's `[keys]` table (see the
[spec reference](https://github.com/rafaelmdc/braidworks/blob/main/weaverkit/docs/spec-reference.md));
`weaverkit verify` asks a new identifier key for a prefix or a reason.
