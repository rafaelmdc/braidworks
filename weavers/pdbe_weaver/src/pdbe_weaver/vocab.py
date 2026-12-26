"""Capabilities and manifest for the weaver — generated from weaver.spec.toml.

The manifest is the machine-readable mirror of the spec; keep them in sync
(``weaverkit verify`` checks this). Edit the spec and regenerate rather than
hand-editing capabilities here.
"""

from __future__ import annotations

from braidworks.core import (
    Capability,
    OutputGroup,
    Provenance,
    TypeStandard,
    WeaverManifest,
)
from braidworks.core.request_policy import RequestPolicy

WEAVER_ID = "pdbe"
WEAVER_VERSION = "0.2.8"
WEAVER_TITLE = "PDB experimental structures via PDBe (accession -> structures)"

# Source/license/citation for automatic references — mirrors weaver.spec.toml.
PROVENANCE = Provenance(
    source_url="https://www.ebi.ac.uk/pdbe",
    license="CC0-1.0",
    citation="https://doi.org/10.1093/nar/gkz990",
    attribution="wwPDB / EMBL-EBI PDBe",
    bibtex="@article{pdbe,\n  author = {Armstrong, David R and Berrisford, John M and Conroy, Matthew J and Gutmanas, Aleksandras and Anyango, Stephen and Choudhary, Preeti and Clark, Alice R and Dana, Jose M and Deshpande, Mandar and Dunlop, Roisin and Gane, Paul and Gáborová, Romana and Gupta, Deepti and Haslam, Pauline and Koča, Jaroslav and Mak, Lora and Mir, Saqib and Mukhopadhyay, Abhik and Nadzirin, Nurul and Nair, Sreenath and Paysan-Lafosse, Typhaine and Pravda, Lukas and Sehnal, David and Salih, Osman and Smart, Oliver and Tolchard, James and Varadi, Mihaly and Svobodova-Vařeková, Radka and Zaki, Hossam and Kleywegt, Gerard J and Velankar, Sameer},\n  title = {PDBe: improved findability of macromolecular structure data in the PDB},\n  journal = {Nucleic Acids Research},\n  year = {2019},\n  doi = {10.1093/nar/gkz990},\n  publisher = {Oxford University Press (OUP)},\n  url = {https://doi.org/10.1093/nar/gkz990},\n}",
)

# What each consumed/produced type means — from the spec's [types] table, else
# weaverkit's key registry. Lets users find fields by meaning.
TYPE_DESCRIPTIONS = {
    "pdb.id": "A PDB / PDBe structure id.",
    "protein.ligand.ids": "PDB chemical component ids of every small molecule seen bound to this protein.",
    "protein.ligand.records": "Every small molecule seen bound to this protein — id, name, PDB entries, role.",
    "protein.uniprot.accession": "UniProt accession for one protein — the main protein join key.",
    "structure.pdb.assemblies": "Observed PDBe assemblies detail with provider identity and availability.",
    "structure.pdb.coordinates": "Observed PDBe coordinates detail with provider identity and availability.",
    "structure.pdb.count": "How many PDB structures cover this protein.",
    "structure.pdb.detail": "Full detail of one PDB structure — title, method, dates, authors.",
    "structure.pdb.entities": "Observed PDBe entities detail with provider identity and availability.",
    "structure.pdb.ids": "Experimental PDB structures of this protein.",
    "structure.pdb.ligands": "Observed PDBe ligands detail with provider identity and availability.",
    "structure.pdb.mappings": "Observed PDBe mappings detail with provider identity and availability.",
    "structure.pdb.method": "How one PDB structure was solved.",
    "structure.pdb.quality": "Observed entry-level PDBe quality metrics with method, availability and missing-value semantics.",
    "structure.pdb.records": "This protein's PDB structures — id, method, resolution, coverage.",
    "structure.pdb.release_date": "When one PDB structure was released.",
    "structure.pdb.residues": "Observed PDBe residues detail with provider identity and availability.",
    "structure.pdb.title": "The title of one PDB structure.",
}

# Each type's identifier standard (CURIE prefix, Biolink class) — from weaverkit's
# key table or the spec's [keys]. Lets results be written as CURIEs.
TYPE_STANDARDS = {
    "pdb.id": TypeStandard(prefix="pdb", category="", text=False),
    "protein.ligand.ids": TypeStandard(
        prefix="pdb.ligand", category="biolink:ChemicalEntity", text=False
    ),
    "protein.uniprot.accession": TypeStandard(
        prefix="UniProtKB", category="biolink:Protein", text=False
    ),
    "structure.pdb.ids": TypeStandard(prefix="pdb", category="", text=False),
}

# How each API backend's provider wants to be asked — from [backend.<name>]
# in the spec; PacedHTTPClient enforces it (rate, in-flight, retries).
REQUEST_POLICIES = {
    "api": RequestPolicy(
        rate=None,
        rate_with_key=None,
        max_in_flight=4,
        chunk_size=200,
        retry_attempts=4,
        retry_statuses=(429, 500, 502, 503, 504),
        max_retry_wait=60.0,
        policy_url="https://www.ebi.ac.uk/pdbe/api/doc/",
    ),
}

# Ids per request for a capability whose endpoint differs from its backend's
# policy ([[capability]] chunk_size); ApiBackend uses it for that capability.
CHUNK_SIZES = {"list_structures": 100, "list_ligands": 1}


def build_manifest(*, backends: tuple[str, ...]) -> WeaverManifest:
    """Declare every capability for the wired-in backends."""
    return WeaverManifest(
        weaver_id=WEAVER_ID,
        version=WEAVER_VERSION,
        title=WEAVER_TITLE,
        provenance=PROVENANCE,
        type_descriptions=dict(TYPE_DESCRIPTIONS),
        type_standards=dict(TYPE_STANDARDS),
        capabilities=(
            Capability(
                id="list_structures",
                consumes=frozenset({"protein.uniprot.accession"}),
                produces=frozenset(
                    {"pdb.id", "structure.pdb.count", "structure.pdb.ids", "structure.pdb.records"}
                ),
                output_groups=(
                    OutputGroup(
                        id="summary",
                        outputs=frozenset({"pdb.id", "structure.pdb.count", "structure.pdb.ids"}),
                    ),
                    OutputGroup(id="full", outputs=frozenset({"structure.pdb.records"})),
                ),
                backends=backends,
                max_batch_size=100,
                set_outputs=frozenset({"pdb.id"}),
                totals={"structure.pdb.ids": "structure.pdb.count"},
                lists=frozenset({"structure.pdb.records"}),
            ),
            Capability(
                id="list_ligands",
                consumes=frozenset({"protein.uniprot.accession"}),
                produces=frozenset({"protein.ligand.ids", "protein.ligand.records"}),
                output_groups=(
                    OutputGroup(
                        id="ligands",
                        outputs=frozenset({"protein.ligand.ids", "protein.ligand.records"}),
                    ),
                ),
                backends=backends,
                max_batch_size=100,
                lists=frozenset({"protein.ligand.ids", "protein.ligand.records"}),
            ),
            Capability(
                id="describe_structure",
                consumes=frozenset({"pdb.id"}),
                produces=frozenset(
                    {
                        "structure.pdb.assemblies",
                        "structure.pdb.coordinates",
                        "structure.pdb.detail",
                        "structure.pdb.entities",
                        "structure.pdb.ligands",
                        "structure.pdb.mappings",
                        "structure.pdb.method",
                        "structure.pdb.quality",
                        "structure.pdb.release_date",
                        "structure.pdb.residues",
                        "structure.pdb.title",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="detail",
                        outputs=frozenset(
                            {
                                "structure.pdb.detail",
                                "structure.pdb.method",
                                "structure.pdb.release_date",
                                "structure.pdb.title",
                            }
                        ),
                    ),
                    OutputGroup(id="quality", outputs=frozenset({"structure.pdb.quality"})),
                    OutputGroup(id="entities", outputs=frozenset({"structure.pdb.entities"})),
                    OutputGroup(id="assemblies", outputs=frozenset({"structure.pdb.assemblies"})),
                    OutputGroup(id="ligands", outputs=frozenset({"structure.pdb.ligands"})),
                    OutputGroup(id="mappings", outputs=frozenset({"structure.pdb.mappings"})),
                    OutputGroup(id="residues", outputs=frozenset({"structure.pdb.residues"})),
                    OutputGroup(id="coordinates", outputs=frozenset({"structure.pdb.coordinates"})),
                ),
                backends=backends,
                max_batch_size=1000,
            ),
        ),
    )
