"""String normalization helpers for deterministic lookup preparation."""

from __future__ import annotations

import re

WHITESPACE_RE = re.compile(r"\s+")
VAGUE_LABEL_TOKENS = {
    "sp.",
    "spp.",
    "uncultured",
    "unclassified",
    "group",
    "cluster",
}
LEVEL_ALIASES = {
    "super kingdom": "superkingdom",
    "domain": "superkingdom",
    "kingdom": "kingdom",
    "phylum": "phylum",
    "division": "phylum",
    "class": "class",
    "order": "order",
    "family": "family",
    "genus": "genus",
    "species": "species",
}


def normalize_name(name: str) -> str:
    """Normalize a user-entered taxon string for lookup.

    This intentionally stays conservative for the deterministic layer.
    It normalizes casing and spacing without attempting typo correction,
    abbreviation expansion, or taxonomy-aware rewriting.
    """

    normalized = name.strip().lower().replace("_", " ")
    return WHITESPACE_RE.sub(" ", normalized)


_AUTHORITY_YEAR_RE = re.compile(r"\b(1[7-9]\d\d|20\d\d)\b")
_QUOTED_NAME_RE = re.compile(r'^"([^"]+)"\s+(.+)$')
_EPITHET_RE = re.compile(r"^[a-z][a-z-]*$")
# An authority starts with an author ("Eggerth", "(Hauduroy", "(ex Wegman") or a
# particle ("de Vos"); a strain label ("O157:H7", "sp. 2001") does not.
_AUTHOR_START_RE = re.compile(r"^\(?(ex )?[A-Z][a-z]")
_RANK_CONNECTORS = {"subsp.", "var.", "pv.", "bv.", "f.", "sv.", "serovar"}
# Lower-case words that start an authority rather than continue a name.
_AUTHORITY_WORDS = {"de", "van", "von", "da", "del", "der", "du", "le", "la", "ex", "et", "and"}


def strip_authority(name_txt: str) -> str | None:
    """Return the bare name from an NCBI name that carries its authority, else None.

    NCBI lists many synonyms only with the authority attached, e.g.
    ``Bacteroides vulgatus Eggerth and Gagnon 1933 (Approved Lists 1980)`` or
    ``"Candidatus Saccharibacteria" Albertsen et al. 2013``, so a researcher's plain
    ``Bacteroides vulgatus`` never equals the stored string (#405). A name counts as
    authority-bearing only when the part after it contains a year.
    """

    text = WHITESPACE_RE.sub(" ", name_txt.strip())
    quoted = _QUOTED_NAME_RE.match(text)
    if quoted:
        bare, rest = quoted.group(1).strip(), quoted.group(2)
        return bare if _AUTHORITY_YEAR_RE.search(rest) else None

    tokens = text.split(" ")
    kept: list[str] = []
    index = 0
    if tokens[0] == "Candidatus" and len(tokens) > 1:
        kept, index = tokens[:2], 2
    elif tokens[0][:1].isupper() or tokens[0].startswith("["):
        kept, index = tokens[:1], 1
    else:
        return None
    while index < len(tokens):
        token = tokens[index]
        if token in _RANK_CONNECTORS and index + 1 < len(tokens):
            kept.extend(tokens[index : index + 2])
            index += 2
            continue
        if _EPITHET_RE.match(token) and token not in _AUTHORITY_WORDS:
            kept.append(token)
            index += 1
            continue
        break
    rest = " ".join(tokens[index:])
    if not rest or not _AUTHORITY_YEAR_RE.search(rest):
        return None
    if not (_AUTHOR_START_RE.match(rest) or tokens[index] in _AUTHORITY_WORDS):
        return None
    return " ".join(kept)


def looks_vague(name: str) -> bool:
    """Flag labels that should generally route to manual review."""

    normalized = normalize_name(name)
    return any(token in normalized.split() or token in normalized for token in VAGUE_LABEL_TOKENS)


def normalize_level(level: str | None) -> str | None:
    """Normalize curator-provided taxonomic levels for soft rank comparison."""

    if level is None:
        return None
    normalized = normalize_name(level).removesuffix(" level")
    return LEVEL_ALIASES.get(normalized, normalized)
