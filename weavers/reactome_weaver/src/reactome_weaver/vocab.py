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

WEAVER_ID = "reactome"
WEAVER_VERSION = "0.2.9"
WEAVER_TITLE = "Reactome pathways (accession -> pathways)"

# Source/license/citation for automatic references — mirrors weaver.spec.toml.
PROVENANCE = Provenance(
    source_url="https://reactome.org",
    license="CC0-1.0",
    citation="https://doi.org/10.1093/nar/gkab1028",
    attribution="Reactome",
    bibtex="@article{reactome,\n  author = {Gillespie, Marc and Jassal, Bijay and Stephan, Ralf and Milacic, Marija and Rothfels, Karen and Senff-Ribeiro, Andrea and Griss, Johannes and Sevilla, Cristoffer and Matthews, Lisa and Gong, Chuqiao and Deng, Chuan and Varusai, Thawfeek and Ragueneau, Eliot and Haider, Yusra and May, Bruce and Shamovsky, Veronica and Weiser, Joel and Brunson, Timothy and Sanati, Nasim and Beckman, Liam and Shao, Xiang and Fabregat, Antonio and Sidiropoulos, Konstantinos and Murillo, Julieth and Viteri, Guilherme and Cook, Justin and Shorser, Solomon and Bader, Gary and Demir, Emek and Sander, Chris and Haw, Robin and Wu, Guanming and Stein, Lincoln and Hermjakob, Henning and D’Eustachio, Peter},\n  title = {The reactome pathway knowledgebase 2022},\n  journal = {Nucleic Acids Research},\n  year = {2021},\n  volume = {50},\n  number = {D1},\n  pages = {D687–D692},\n  doi = {10.1093/nar/gkab1028},\n  publisher = {Oxford University Press (OUP)},\n  url = {https://doi.org/10.1093/nar/gkab1028},\n}",
)

# What each consumed/produced type means — from the spec's [types] table, else
# weaverkit's key registry. Lets users find fields by meaning.
TYPE_DESCRIPTIONS = {
    "pathway.reactome.count": "How many Reactome pathways this protein is in.",
    "pathway.reactome.detail": "Full detail of one Reactome pathway — name, species, disease flag, type.",
    "pathway.reactome.display_name": "The name of one Reactome pathway.",
    "pathway.reactome.evidence": "Observed Reactome curation, literature and inference assertions.",
    "pathway.reactome.hierarchy": "Direct observed hasEvent children with distinct pathway/reaction types.",
    "pathway.reactome.id": "A Reactome pathway id.",
    "pathway.reactome.in_disease": "Whether one Reactome pathway is disease-associated.",
    "pathway.reactome.names": "The Reactome pathways this protein takes part in.",
    "pathway.reactome.participants": "Typed provider participant references with numeric IDs scoped to observed release.",
    "pathway.reactome.reactions": "Recursive reaction-like event listing: every reaction, its count and source.",
    "pathway.reactome.records": "This protein's Reactome pathways — stable id, name, in-disease flag.",
    "pathway.reactome.species": "The species of one Reactome pathway.",
    "protein.uniprot.accession": "UniProt accession for one protein — the main protein join key.",
    "reaction.reactome.detail": "Source reaction participants, literature, curation and inference assertions.",
    "reaction.reactome.id": "Reactome reaction-like event stable identifier; produced by recursive pathway listing and consumed by describe_reaction.",
    "reaction.reactome.records": "Every Reactome reaction a protein takes part in — id, name, class, species, disease flag.",
}

# Each type's identifier standard (CURIE prefix, Biolink class) — from weaverkit's
# key table or the spec's [keys]. Lets results be written as CURIEs.
TYPE_STANDARDS = {
    "pathway.reactome.id": TypeStandard(prefix="REACT", category="biolink:Pathway", text=False),
    "protein.uniprot.accession": TypeStandard(
        prefix="UniProtKB", category="biolink:Protein", text=False
    ),
    "reaction.reactome.id": TypeStandard(
        prefix="REACT", category="biolink:MolecularActivity", text=False
    ),
}

# How each API backend's provider wants to be asked — from [backend.<name>]
# in the spec; PacedHTTPClient enforces it (rate, in-flight, retries).
REQUEST_POLICIES = {
    "api": RequestPolicy(
        rate=None,
        rate_with_key=None,
        max_in_flight=4,
        chunk_size=100,
        retry_attempts=4,
        retry_statuses=(429, 500, 502, 503, 504),
        max_retry_wait=60.0,
        policy_url="https://reactome.org/ContentService/",
    ),
}

# Ids per request for a capability whose endpoint differs from its backend's
# policy ([[capability]] chunk_size); ApiBackend uses it for that capability.
CHUNK_SIZES = {"list_pathways": 1, "list_protein_reactions": 1, "list_reactions": 1}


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
                id="list_pathways",
                consumes=frozenset({"protein.uniprot.accession"}),
                produces=frozenset(
                    {
                        "pathway.reactome.count",
                        "pathway.reactome.id",
                        "pathway.reactome.names",
                        "pathway.reactome.records",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="summary",
                        outputs=frozenset(
                            {
                                "pathway.reactome.count",
                                "pathway.reactome.id",
                                "pathway.reactome.names",
                            }
                        ),
                    ),
                    OutputGroup(id="full", outputs=frozenset({"pathway.reactome.records"})),
                ),
                backends=backends,
                max_batch_size=25,
                set_outputs=frozenset({"pathway.reactome.id"}),
                totals={"pathway.reactome.names": "pathway.reactome.count"},
                lists=frozenset({"pathway.reactome.records"}),
            ),
            Capability(
                id="describe_pathway",
                consumes=frozenset({"pathway.reactome.id"}),
                produces=frozenset(
                    {
                        "pathway.reactome.detail",
                        "pathway.reactome.display_name",
                        "pathway.reactome.evidence",
                        "pathway.reactome.hierarchy",
                        "pathway.reactome.in_disease",
                        "pathway.reactome.participants",
                        "pathway.reactome.species",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="detail",
                        outputs=frozenset(
                            {
                                "pathway.reactome.detail",
                                "pathway.reactome.display_name",
                                "pathway.reactome.in_disease",
                                "pathway.reactome.species",
                            }
                        ),
                    ),
                    OutputGroup(id="hierarchy", outputs=frozenset({"pathway.reactome.hierarchy"})),
                    OutputGroup(
                        id="participants", outputs=frozenset({"pathway.reactome.participants"})
                    ),
                    OutputGroup(id="evidence", outputs=frozenset({"pathway.reactome.evidence"})),
                ),
                backends=backends,
                max_batch_size=1000,
            ),
            Capability(
                id="list_protein_reactions",
                consumes=frozenset({"protein.uniprot.accession"}),
                produces=frozenset({"reaction.reactome.id", "reaction.reactome.records"}),
                output_groups=(
                    OutputGroup(
                        id="reactions",
                        outputs=frozenset({"reaction.reactome.id", "reaction.reactome.records"}),
                    ),
                ),
                backends=backends,
                max_batch_size=25,
                set_outputs=frozenset({"reaction.reactome.id"}),
                lists=frozenset({"reaction.reactome.records"}),
            ),
            Capability(
                id="list_reactions",
                consumes=frozenset({"pathway.reactome.id"}),
                produces=frozenset({"pathway.reactome.reactions", "reaction.reactome.id"}),
                output_groups=(
                    OutputGroup(
                        id="reactions",
                        outputs=frozenset({"pathway.reactome.reactions", "reaction.reactome.id"}),
                    ),
                ),
                backends=backends,
                max_batch_size=25,
                set_outputs=frozenset({"reaction.reactome.id"}),
            ),
            Capability(
                id="describe_reaction",
                consumes=frozenset({"reaction.reactome.id"}),
                produces=frozenset({"reaction.reactome.detail"}),
                output_groups=(
                    OutputGroup(id="detail", outputs=frozenset({"reaction.reactome.detail"})),
                ),
                backends=backends,
                max_batch_size=1000,
            ),
        ),
    )
