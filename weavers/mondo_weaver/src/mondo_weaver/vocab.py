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

WEAVER_ID = "mondo"
WEAVER_VERSION = "0.3.4"
WEAVER_TITLE = (
    "MONDO disease ontology (MeSH/MedDRA id or disease name -> unified MONDO id + is-a ancestors)"
)

# Source/license/citation for automatic references — mirrors weaver.spec.toml.
PROVENANCE = Provenance(
    source_url="https://mondo.monarchinitiative.org",
    license="CC-BY-4.0",
    citation="https://doi.org/10.1093/genetics/iyaf215",
    attribution="Mondo Disease Ontology (Vasilevsky et al., Monarch Initiative)",
    bibtex="@article{mondo,\n  author = {Vasilevsky, Nicole A and Toro, Sabrina and Matentzoglu, Nicolas and Flack, Joseph E and Mullen, Kathleen R and Hegde, Harshad and Gehrke, Sarah and Whetzel, Patricia L and Shwetar, Yousif and Harris, Nomi L and Ngu, Mee S and Alyea, Gioconda L and Kane, Megan S and Roncaglia, Paola and Sid, Eric and Thaxton, Courtney L and Wood, Valerie and Abraham, Roshini S and Achatz, Maria Isabel and Ajuyah, Pamela and Amberger, Joanna S and Babb, Lawrence and Baker, Jasmine and Balhoff, James P and Berg, Jonathan S and Bhalla, Amol and Bofill-De Ros, Xavier and Braun, Ian R and Broeren, Eleanor C and Byer, Blake K and Byrne, Alicia B and Callahan, Tiffany J and Carmody, Leigh C and Chan, Lauren E and Clause, Amanda R and Cohen, Julie S and DeLuca, Marcello and Deuitch, Natalie T and Flowers, May and Fraser, Jamie and Fujiwara, Toyofumi and Gitau, Vanessa and Goldstein, Jennifer L and Gration, Dylan and Groza, Tudor and Gyori, Benjamin M and Hankey, William and Hilton, Jason A and Himmelstein, Daniel S and Hong, Stephanie S and Hoyt, Charles T and Huether, Robert and Hurwitz, Eric and Jacobsen, Julius O B and Kikuchi, Atsuo and Köhler, Sebastian and Korn, Daniel R and Lagorce, David and Laraway, Bryan J and Li, Jane Y and Malheiro, Adriana J and McLaughlin, James and Meldal, Birgit H M and Mohan, Shruthi and Moxon, Sierra A T and Munoz-Torres, Monica C and Nelson, Tristan H and Nicholas, Frank W and Ochoa, David and Olson, Daniel and Oprea, Tudor I and Oskotsky, Tomiko T and Osumi-Sutherland, David and Paris, Kelley and Parkinson, Helen E and Pendlington, Zoë M and Peng, Xiao P and Pizzino, Amy and Plon, Sharon E and Powell, Bradford C and Ratliff, Julie C and Rehm, Heidi L and Remennik, Lyubov and Riggs, Erin R and Roberts, Sean and Robinson, Peter N and Ross, Justyne E and Schaper, Kevin and Schilder, Brian M and Schmidt, Johanna L and Sharp, Elliott W and Similuk, Morgan N and Smedley, Damian and Sneddon, Tam P and Sparks, Rachel and Stefancsik, Ray and Stupp, Gregory S and Sundar, Shilpa and Takatsuki, Terue and Tammen, Imke and Tshering, Kezang C and Unni, Deepak R and Valasek, Eloise and Vanderver, Adeline and Wagner, Alex H and Webb, Ryan F and Welter, Danielle and Yaya-Stupp, Doron and Zankl, Andreas and Zhang, Xingmin Aaron and McMurry, Julie A and Chute, Christopher G and Hamosh, Ada and Mungall, Christopher J and Haendel, Melissa A},\n  title = {Mondo: integrating disease terminology across communities},\n  journal = {GENETICS},\n  year = {2025},\n  volume = {232},\n  number = {4},\n  doi = {10.1093/genetics/iyaf215},\n  publisher = {Oxford University Press (OUP)},\n  url = {https://doi.org/10.1093/genetics/iyaf215},\n}",
)

# What each consumed/produced type means — from the spec's [types] table, else
# weaverkit's key registry. Lets users find fields by meaning.
TYPE_DESCRIPTIONS = {
    "disease.meddra.id": "A MedDRA id for a disease (e.g. 10009888) — an entry point for disease-ontology lookups; produced by MedDRA-coded microbe–disease datasets (Disbiome).",
    "disease.mesh.id": "A MeSH descriptor id for a disease (e.g. D003093) — an entry point for disease-ontology lookups; produced by MeSH-coded microbe–disease datasets.",
    "disease.mondo.id": "MONDO Disease Ontology id for one disease — the unified disease join key that harmonizes MeSH / MedDRA / DOID / OMIM identities.",
    "disease.mondo.rare": "Whether MONDO tags this disease as rare.",
    "disease.name": "A disease name (e.g. 'ulcerative colitis') — a free-text entry point that resolves to a disease ontology term via label/synonym matching.",
    "disease.ontology.ancestors": "This disease's full is-a ancestor lineage in MONDO (up to the root), a list of {mondo_id, name} — the disease-hierarchy feature / similarity basis.",
    "disease.ontology.definition": "Observed MONDO definition text; absent definitions remain unknown.",
    "disease.ontology.depth": "This disease's minimum is-a distance to a MONDO root (how specific the term is).",
    "disease.ontology.external_mappings": "Release-matched typed SSSOM records and source provenance.",
    "disease.ontology.history": "MONDO current/obsolete status with observed replacement/consider targets and source release identity.",
    "disease.ontology.mapping.records": "Observed MONDO mapping relations and source evidence.",
    "disease.ontology.name": "The MONDO term name for this disease.",
    "disease.ontology.parents": "This disease's direct is-a parents in MONDO — a list of {mondo_id, name}.",
    "disease.ontology.subsets": "The MONDO subsets a disease is tagged with — rare, nord_rare, clingen, obsoletion_candidate, …",
}

# Each type's identifier standard (CURIE prefix, Biolink class) — from weaverkit's
# key table or the spec's [keys]. Lets results be written as CURIEs.
TYPE_STANDARDS = {
    "disease.meddra.id": TypeStandard(
        prefix="MEDDRA", category="biolink:Disease", text=False, reason=""
    ),
    "disease.mesh.id": TypeStandard(
        prefix="MESH", category="biolink:Disease", text=False, reason=""
    ),
    "disease.mondo.id": TypeStandard(
        prefix="MONDO", category="biolink:Disease", text=False, reason=""
    ),
    "disease.name": TypeStandard(prefix="", category="", text=True, reason=""),
}

# How each API backend's provider wants to be asked: add [backend.<name>]
# to the spec (rate, max_in_flight, chunk_size, policy_url) and regenerate.
REQUEST_POLICIES: dict = {}

# Ids per request for a capability whose endpoint differs from its backend's
# policy ([[capability]] chunk_size); ApiBackend uses it for that capability.
CHUNK_SIZES = {}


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
                id="mondo.lookup_by_mesh",
                consumes=frozenset({"disease.mesh.id"}),
                produces=frozenset(
                    {
                        "disease.mondo.id",
                        "disease.ontology.ancestors",
                        "disease.ontology.depth",
                        "disease.ontology.mapping.records",
                        "disease.ontology.name",
                        "disease.ontology.parents",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="identity",
                        outputs=frozenset(
                            {
                                "disease.mondo.id",
                                "disease.ontology.mapping.records",
                                "disease.ontology.name",
                            }
                        ),
                    ),
                    OutputGroup(
                        id="term",
                        outputs=frozenset({"disease.ontology.depth", "disease.ontology.parents"}),
                    ),
                    OutputGroup(id="ancestors", outputs=frozenset({"disease.ontology.ancestors"})),
                ),
                backends=backends,
                always_computed_groups=frozenset({"identity"}),
            ),
            Capability(
                id="mondo.lookup_by_meddra",
                consumes=frozenset({"disease.meddra.id"}),
                produces=frozenset(
                    {
                        "disease.mondo.id",
                        "disease.ontology.ancestors",
                        "disease.ontology.depth",
                        "disease.ontology.mapping.records",
                        "disease.ontology.name",
                        "disease.ontology.parents",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="identity",
                        outputs=frozenset(
                            {
                                "disease.mondo.id",
                                "disease.ontology.mapping.records",
                                "disease.ontology.name",
                            }
                        ),
                    ),
                    OutputGroup(
                        id="term",
                        outputs=frozenset({"disease.ontology.depth", "disease.ontology.parents"}),
                    ),
                    OutputGroup(id="ancestors", outputs=frozenset({"disease.ontology.ancestors"})),
                ),
                backends=backends,
                always_computed_groups=frozenset({"identity"}),
            ),
            Capability(
                id="mondo.lookup_by_name",
                consumes=frozenset({"disease.name"}),
                produces=frozenset(
                    {
                        "disease.mondo.id",
                        "disease.ontology.ancestors",
                        "disease.ontology.depth",
                        "disease.ontology.mapping.records",
                        "disease.ontology.name",
                        "disease.ontology.parents",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="identity",
                        outputs=frozenset(
                            {
                                "disease.mondo.id",
                                "disease.ontology.mapping.records",
                                "disease.ontology.name",
                            }
                        ),
                    ),
                    OutputGroup(
                        id="term",
                        outputs=frozenset({"disease.ontology.depth", "disease.ontology.parents"}),
                    ),
                    OutputGroup(id="ancestors", outputs=frozenset({"disease.ontology.ancestors"})),
                ),
                backends=backends,
                always_computed_groups=frozenset({"identity"}),
            ),
            Capability(
                id="describe_disease",
                consumes=frozenset({"disease.mondo.id"}),
                produces=frozenset(
                    {
                        "disease.mondo.rare",
                        "disease.ontology.ancestors",
                        "disease.ontology.definition",
                        "disease.ontology.depth",
                        "disease.ontology.external_mappings",
                        "disease.ontology.history",
                        "disease.ontology.name",
                        "disease.ontology.parents",
                        "disease.ontology.subsets",
                    }
                ),
                output_groups=(
                    OutputGroup(id="identity", outputs=frozenset({"disease.ontology.name"})),
                    OutputGroup(
                        id="definition", outputs=frozenset({"disease.ontology.definition"})
                    ),
                    OutputGroup(id="history", outputs=frozenset({"disease.ontology.history"})),
                    OutputGroup(
                        id="subsets",
                        outputs=frozenset({"disease.mondo.rare", "disease.ontology.subsets"}),
                    ),
                    OutputGroup(
                        id="term",
                        outputs=frozenset({"disease.ontology.depth", "disease.ontology.parents"}),
                    ),
                    OutputGroup(id="ancestors", outputs=frozenset({"disease.ontology.ancestors"})),
                    OutputGroup(
                        id="mappings", outputs=frozenset({"disease.ontology.external_mappings"})
                    ),
                ),
                backends=backends,
                always_computed_groups=frozenset({"identity"}),
                lists=frozenset({"disease.ontology.subsets"}),
            ),
        ),
    )
