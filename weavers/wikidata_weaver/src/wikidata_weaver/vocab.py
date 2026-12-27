"""Capabilities and manifest for the weaver — generated from weaver.spec.toml.

The manifest is the machine-readable mirror of the spec; keep them in sync
(``weaverkit verify`` checks this). Edit the spec and regenerate rather than
hand-editing capabilities here.
"""

from __future__ import annotations

from braidworks.core import (
    Capability,
    OutputGroup,
    Parameter,
    Provenance,
    RequestPolicy,
    TypeStandard,
    WeaverManifest,
)

WEAVER_ID = "wikidata"
WEAVER_VERSION = "0.1.17"
WEAVER_TITLE = "Wikidata taxon names (scientific name -> QID, vernacular names, enwiki title)"

# Source/license/citation for automatic references — mirrors weaver.spec.toml.
PROVENANCE = Provenance(
    source_url="https://www.wikidata.org/",
    license="CC0-1.0",
    citation="Wikidata, the free knowledge base. https://www.wikidata.org/",
    attribution="Wikidata contributors (CC0)",
)

# What each consumed/produced type means — from the spec's [types] table, else
# weaverkit's key registry. Lets users find fields by meaning.
TYPE_DESCRIPTIONS = {
    "ncbi.taxon.id": "NCBI Taxonomy id for one organism — the main organism join key.",
    "organism.scientific_name": "An organism's canonical scientific name — joins clade-keyed datasets.",
    "organism.vernacular_names": "Common (vernacular) names for one taxon, from Wikidata.",
    "wikidata.identity": "Requested/current QID, observed redirect and scientific-name source claims.",
    "wikidata.localized": "Localized label/description with requested and actual language plus explicit English fallback.",
    "wikidata.qid": "Wikidata item id (Qxxxx) for one taxon — joins Wikidata/Wikipedia datasets.",
    "wikidata.sitelinks": "Language/site links associated with a Wikidata taxon item.",
    "wikidata.taxon.xrefs": "A taxon's ids in other databases (NCBI Taxonomy, GBIF, iNaturalist, EOL, ITIS), keyed by Bioregistry prefix.",
    "wikipedia.title": "English Wikipedia article title for one taxon — the pageviews join key.",
}

# Each type's identifier standard (CURIE prefix, Biolink class) — from weaverkit's
# key table or the spec's [keys]. Lets results be written as CURIEs.
TYPE_STANDARDS = {
    "ncbi.taxon.id": TypeStandard(
        prefix="NCBITaxon", category="biolink:OrganismTaxon", text=False, reason=""
    ),
    "organism.scientific_name": TypeStandard(prefix="", category="", text=True, reason=""),
    "wikidata.qid": TypeStandard(prefix="WIKIDATA", category="", text=False, reason=""),
    "wikipedia.title": TypeStandard(prefix="", category="", text=True, reason=""),
}

# How each API backend's provider wants to be asked — from [backend.<name>]
# in the spec; PacedHTTPClient enforces it (rate, in-flight, retries).
REQUEST_POLICIES = {
    "api": RequestPolicy(
        rate=None,
        rate_with_key=None,
        max_in_flight=3,
        chunk_size=50,
        retry_attempts=4,
        retry_statuses=(429, 500, 502, 503, 504),
        max_retry_wait=90.0,
        policy_url="https://www.mediawiki.org/wiki/Wikidata_Query_Service/User_Manual#Query_limits",
        retry_budget=90.0,
    ),
}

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
                id="resolve_taxon",
                consumes=frozenset({"organism.scientific_name"}),
                produces=frozenset(
                    {
                        "organism.vernacular_names",
                        "wikidata.qid",
                        "wikidata.sitelinks",
                        "wikipedia.title",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="core",
                        outputs=frozenset(
                            {"wikidata.qid", "wikidata.sitelinks", "wikipedia.title"}
                        ),
                    ),
                    OutputGroup(id="names", outputs=frozenset({"organism.vernacular_names"})),
                ),
                backends=tuple(b for b in ("api",) if b in backends),
                always_computed_groups=frozenset({"core"}),
                parameters=(
                    Parameter(
                        name="expected_rank",
                        type="string",
                        enum=(),
                        default=None,
                        description="Taxon rank (P105 English label, e.g. 'order', 'genus') used to disambiguate a cross-code homonym: when a scientific name resolves to several Wikidata items, the one whose rank matches is chosen. Omit to leave such names ambiguous (the historical behaviour).",
                    ),
                ),
            ),
            Capability(
                id="map_from_taxid",
                consumes=frozenset({"ncbi.taxon.id"}),
                produces=frozenset(
                    {
                        "organism.vernacular_names",
                        "wikidata.qid",
                        "wikidata.sitelinks",
                        "wikipedia.title",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="core",
                        outputs=frozenset(
                            {"wikidata.qid", "wikidata.sitelinks", "wikipedia.title"}
                        ),
                    ),
                    OutputGroup(id="names", outputs=frozenset({"organism.vernacular_names"})),
                ),
                backends=tuple(b for b in ("api",) if b in backends),
                always_computed_groups=frozenset({"core"}),
            ),
            Capability(
                id="describe_taxon",
                consumes=frozenset({"wikidata.qid"}),
                produces=frozenset(
                    {
                        "wikidata.identity",
                        "wikidata.localized",
                        "wikidata.sitelinks",
                        "wikidata.taxon.xrefs",
                        "wikipedia.title",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="core",
                        outputs=frozenset(
                            {"wikidata.identity", "wikidata.sitelinks", "wikipedia.title"}
                        ),
                    ),
                    OutputGroup(id="localized", outputs=frozenset({"wikidata.localized"})),
                    OutputGroup(id="xrefs", outputs=frozenset({"wikidata.taxon.xrefs"})),
                ),
                backends=tuple(b for b in ("api",) if b in backends),
                max_batch_size=50,
                parameters=(
                    Parameter(
                        name="language",
                        type="string",
                        enum=(),
                        default="en",
                        description="Localized label/description language, with explicit English fallback; Wikipedia titles remain English",
                    ),
                ),
            ),
        ),
    )
