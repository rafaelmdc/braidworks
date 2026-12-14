# Standard identifiers: Bioregistry prefixes and Biolink types (P1.10 #442)

## Why

Braidworks names its keys itself (`ncbi.taxon.id`, `protein.uniprot.accession`).
Reviewers who know BioThings Explorer or the Translator ecosystem will ask why it does
not use the community standards. Where a standard exists, Braidworks follows it
(see the follow-standards rule): every identifier key says which registered identifier
space it holds and what kind of thing it identifies, and results can be written as the
CURIEs those tools exchange.

## Goals

- Every identifier key has a prefix and a Biolink category, or a written reason it has
  no prefix. Text keys (`organism.name`, `disease.name`, `protein.query`, `gene.symbol`,
  `wikipedia.title` …) are marked as text.
- Results can be written as CURIEs in Python, the CLI and the browser.
- CI checks every prefix and category against the standards, so a typo or a retired
  prefix fails.
- `verify` makes a new identifier key declare its prefix (or a reason).
- `keys-index.md` and `braidworks keys` show each key's prefix and Biolink category.
- #408 gains a "standard identifiers" row.

## Non-goals

- Renaming keys. `ncbi.taxon.id` stays `ncbi.taxon.id`; nothing breaks.
- Changing what values look like by default. CURIEs are an output option.
- Writing SSSOM files. The issue lists SSSOM "where Braidworks writes mappings out";
  it writes none today, so this is out of scope until it does.
- Checking every value against Bioregistry's regular expressions (several are wrong or
  loose, e.g. STRING's). Golden examples are not pattern-checked.
- Submitting new prefixes to Bioregistry. The docs list candidates; the owner submits.

## Anti-goals

- Biology in core. Core gets a domain-neutral prefix string and category string per key.
- An invented prefix. A key with no registered prefix has none, with its reason.
- Doubled prefixes (`GO:GO:0006915`).
- Prefixing what the user typed: the `input` column stays as given.

## Approaches

How the prefix is written (decided by the owner, 2026-12-14):

- A. Bioregistry's normalized form (`ncbitaxon:9606`, `uniprot:P04637`).
- **B. The Biolink/Translator form (`NCBITaxon:9606`, `UniProtKB:P04637`,
  `NCBIGene:7157`). Chosen:** it is what the ontologies, Translator, BioThings and SSSOM
  files use, values such as `GO:0006915` and `MONDO:0005101` already arrive in it, and
  Bioregistry knows every Biolink prefix as a synonym, so each one is still checked.

Where the table lives at run time (my call):

- Core's `keytypes.py` (like `CANONICAL_TYPES`): one place, but biology in core and only
  shared keys.
- **Each weaver's manifest, copied from `keys.py`. Chosen:** the same path
  `type_descriptions` already takes (registry → spec → generated `vocab.py` → manifest,
  compared by conformance), so core stays neutral, keys declared outside this repository
  can carry their own prefix, and the table reaches runtime without weaverkit.

## Design

### The table (`weaverkit/src/weaverkit/keys.py`)

A new `KEY_STANDARDS: dict[str, KeyStandard]` beside `SHARED_KEYS` and `OUTPUT_KEYS`.
`KeyStandard(kind, prefix="", category="", reason="")`:

- `kind="identifier"`: `prefix` is the written CURIE prefix; `category` a Biolink class
  CURIE (`biolink:Gene`). `prefix=""` only with a `reason`.
- `kind="text"`: free text or a name; no prefix, no category.
- `kind="value"`: a structured or measured value (`ncbi.taxon.lineage`,
  `ncbi.taxon.rank` is text); no prefix.

Every shared key has an entry. Output keys need one only when they hold identifiers
(`ncbi.taxon.parent_id`, `structure.pdb.ids`, `structure.alphafold.entry_id`,
`chembl.id`, `drugbank.id`, `orthodb.group`, `eggnog.group`); a key absent from the table
holds values (records, counts, text) and is never prefixed.

The prefix rule: Biolink's prefix when the Biolink model has one for that Bioregistry
resource; otherwise Bioregistry's preferred prefix, else its normalized prefix. Starting
assignments (checked against bioregistry and biolink-model on 2026-12-14):

| Key | Prefix | Biolink category |
|---|---|---|
| ncbi.taxon.id, ncbi.taxon.species_id, ncbi.taxon.parent_id | NCBITaxon | OrganismTaxon |
| gtdb.taxon.id | gtdb | OrganismTaxon |
| wikidata.qid | WIKIDATA | (none: any kind of item) |
| protein.uniprot.accession | UniProtKB | Protein |
| string.id, refseq.protein.id, protein.ensembl.id | string, refseq, ENSEMBL | Protein |
| gene.ncbi.id, gene.ensembl.id, gene.hgnc.id | NCBIGene, ENSEMBL, HGNC | Gene |
| nucleotide.insdc.accession | insdc | NucleicAcidEntity |
| go.term | GO | (none: spans three Biolink classes) |
| enzyme.ec | EC | MolecularActivity |
| chem.chebi.id, chembl.id, drugbank.id | CHEBI, CHEMBL.COMPOUND, DRUGBANK | ChemicalEntity / MolecularEntity / Drug |
| reaction.reactome.id, reaction.rhea.id, reaction.vmh.id | REACT, RHEA, vmhreaction | MolecularActivity |
| pathway.reactome.id, pathway.kegg.id | REACT, KEGG.PATHWAY | Pathway |
| protein.interpro.id, protein.pfam.id | interpro, PFAM | ProteinFamily |
| pdb.id, structure.pdb.ids | pdb | (none in Biolink) |
| metagenome.run_id | insdc.run | (none) |
| genome.accession | ncbi.assembly | Genome |
| disease.mondo.id, disease.mesh.id, disease.meddra.id | MONDO, MESH, MEDDRA | Disease |
| microbe.bacdive.strain_id | bacdive | OrganismTaxon |
| orthodb.group, eggnog.group | orthodb, EGGNOG | GeneFamily |

No registered prefix, with reasons: `culture.collection.id` (values span many
collections, DSM, ATCC, JCM …; each collection has its own prefix, so one key cannot
name one), `disease.disbiome.id`, `microbe.agora.reconstruction_id`,
`structure.alphafold.model_id` / `structure.alphafold.entry_id` (no AlphaFold DB prefix
in Bioregistry yet). The builder may correct any row the checks reject, and records why.
`eggnog` is marked deprecated in Bioregistry: keep it only if the check allows
deprecated-with-replacement, else use the replacement or give a reason.

### Core (domain-neutral)

- `TypeStandard(prefix: str = "", category: str = "", text: bool = False)` in
  `braidworks.core.capability`, round-tripping through `to_json`/`from_json`.
- `WeaverManifest.type_standards: dict[str, TypeStandard]`, written to JSON only when
  non-empty (old manifests load unchanged).
- The registry merges every weaver's `type_standards` into one map. Two weavers that
  disagree on a key: the first registered wins and a warning names both (conformance
  prevents this for weavers built from `keys.py`).
- `curie(prefix, value) -> str`: `prefix:value`, unless the value already starts with
  that prefix and a colon, compared case-insensitively (`GO:0006915` stays). Lists map
  element-wise; dicts and other structured values are left alone.

### Weavers

`weaverkit.spec.type_standards(spec)` computes the entries for every type a spec uses,
from `KEY_STANDARDS`, overridden by the spec's own declaration for keys it introduces.
The scaffold writes them into `vocab.py`; conformance compares the manifest with the
spec, as it does for `type_descriptions`. Every weaver is regenerated (by the safe
regeneration path; `ncbi_weaver` by hand) and patch-bumped, with its core floor raised.

A spec's `[keys]` table grows an optional form for keys it introduces:
`"drug.thing.id" = { description = "…", prefix = "…", category = "biolink:…" }` or
`{ description = "…", text = true }` or `{ description = "…", reason = "…" }`. The plain
string form still works and means "no standard declared".

### Checks

- A weaverkit test (with `bioregistry` and `biolink-model` as test dependencies only)
  checks each prefix: Bioregistry normalizes it, it is not deprecated without a stated
  replacement, and it is the Biolink form when the Biolink model has one. Each category
  must be a class in the Biolink model.
- Every shared key has an entry; every output key whose name ends in `.id`, `.ids`,
  `.accession` or `.group` has one.
- `verify`: an error when a key the spec introduces (`[keys]`) is an identifier-like name
  with neither a prefix, `text = true`, nor a reason.

### Output

- Python: `curies=True` on `Result.to_csv`, `to_pandas`, `to_json`, `save`, `to_excel`
  (and the module-level helpers that call them). `result.rows` stays raw.
- CLI: `braidworks get … --curies` for every output format.
- Browser: a "Write IDs as CURIEs" tick in the download panel, and the same choice for
  the table on screen.
- The Sources sheet/file lists each column's prefix and Biolink category.

### Docs

- `keys-index.md` (via `make index`) gains prefix and category columns; `braidworks keys`
  prints them.
- A "Standard identifiers" reference page: the rule, the table, the keys with no prefix
  and why, and which could be proposed to Bioregistry.
- The spec reference documents the new `[keys]` form.
- #408's comparison table gains a "standard identifiers" row.

## Left to the builder

- Exact Biolink classes where the table above says "none" or offers a choice, as long as
  each is a real Biolink class or deliberately empty.
- Whether the browser's on-screen CURIE choice is a toggle or follows the download tick.
- The message wording of warnings and errors (plain copy).
