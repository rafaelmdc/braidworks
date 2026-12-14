"""Automatic references: turn the sources a braid touched into citations.

The runtime half of issue #1. Every weaver carries
:class:`~braidworks.core.capability.Provenance`; given the weavers a braid used (its
steps name them) and the registry that holds their manifests, this builds a deduped,
deterministically-ordered bibliography whose form is driven by each source's license
(see :mod:`braidworks.core.licenses`). Attach it to a result, print it from the CLI, or
render it in the visualizer.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from braidworks.core.licenses import (
    ATTRIBUTION_REQUIRED,
    CITE_REQUESTED,
    citation_requirement,
)

if TYPE_CHECKING:
    from braidworks.core.braid import Braid
    from braidworks.core.registry import BraidRegistry


@dataclass(frozen=True)
class Reference:
    """One source to credit, with its license-driven citation requirement."""

    weaver_id: str
    source_url: str
    license: str
    citation: str
    attribution: str
    requirement: str  # citation_requirement(license): cite_requested / ... / restricted
    bibtex: str = ""  # a ready BibTeX entry from the source's provenance, if it has one

    def render(self) -> str:
        """A one-line human citation, phrased per the license requirement."""
        who = self.attribution or self.weaver_id
        src = f" — {self.source_url}" if self.source_url else ""
        if self.requirement == ATTRIBUTION_REQUIRED:
            note = "attribution required"
        elif self.requirement == CITE_REQUESTED:
            note = "citation requested"
        elif self.license == "CC-BY-NC-4.0":
            note = "attribution required; noncommercial reuse only, confirm license terms"
        else:
            note = "reuse terms unverified, confirm before redistribution"
        lic = self.license or "unspecified"
        cite = f" Cite: {self.citation}." if self.citation else ""
        return f"{who}{src} (licensed {lic}; {note}).{cite}"

    def to_json(self) -> dict[str, Any]:
        out = {
            "weaver_id": self.weaver_id,
            "source_url": self.source_url,
            "license": self.license,
            "citation": self.citation,
            "attribution": self.attribution,
            "requirement": self.requirement,
        }
        if self.bibtex:
            out["bibtex"] = self.bibtex
        return out

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Reference:
        return cls(
            weaver_id=data["weaver_id"],
            source_url=data.get("source_url", ""),
            license=data.get("license", ""),
            citation=data.get("citation", ""),
            attribution=data.get("attribution", ""),
            requirement=data.get("requirement", ""),
            bibtex=data.get("bibtex", ""),
        )


def references_for(weaver_ids: Iterable[str], registry: BraidRegistry) -> tuple[Reference, ...]:
    """References for the given weavers, deduped and ordered by weaver_id.

    Weavers with no provenance (or empty provenance) contribute nothing — a missing
    citation is silently omitted rather than rendered as a blank entry.
    """
    refs: dict[str, Reference] = {}
    for wid in set(weaver_ids):
        manifest = registry.get_manifest(wid)
        if manifest is None or manifest.provenance is None or manifest.provenance.is_empty():
            continue
        p = manifest.provenance
        refs[wid] = Reference(
            weaver_id=wid,
            source_url=p.source_url,
            license=p.license,
            citation=p.citation,
            attribution=p.attribution,
            requirement=citation_requirement(p.license),
            bibtex=p.bibtex,
        )
    return tuple(refs[wid] for wid in sorted(refs))


def references_for_braid(braid: Braid, registry: BraidRegistry) -> tuple[Reference, ...]:
    """References for every weaver a braid's steps invoke."""
    return references_for((step.weaver_id for step in braid.steps), registry)


@dataclass(frozen=True)
class UsedSource:
    """One source that answered in a run, through one backend, at one version."""

    weaver_id: str
    backend: str
    fingerprint: str | None


# A step "used" a source when it ran and answered, found or not found. An "ok" with no
# backend means the value was already present, so no source was asked.
_USED_STATUSES = frozenset({"ok", "no_match"})


def used_sources(result: Any, braids: Iterable[Braid]) -> list[UsedSource]:
    """The sources that answered at least one row of ``result``, sorted and deduped.

    ``result`` is an ``ExecutionResult``; ``braids`` are the plans it ran, which map each
    completion record's capability back to its weaver.
    """
    weaver_of = {step.capability_id: step.weaver_id for braid in braids for step in braid.steps}
    sets = list(result.resolved)
    sets += [ss for ss, _ in result.unresolved]
    sets += [item.strand_set for item in result.review_queue]
    sets += [error.strand_set for error in result.errors]
    used: set[UsedSource] = set()
    for ss in sets:
        for outcome in ss.completion:
            # Records name their weaver; older records fall back to the braid's map.
            weaver_id = outcome.weaver_id or weaver_of.get(outcome.capability_id)
            if weaver_id and outcome.backend and outcome.status in _USED_STATUSES:
                used.add(UsedSource(weaver_id, outcome.backend, outcome.fingerprint))
    return sorted(used, key=lambda u: (u.weaver_id, u.backend, u.fingerprint or ""))


def format_references(refs: Iterable[Reference]) -> str:
    """Render references as a plain-text bullet bibliography ('' if none)."""
    lines = [f"- {r.render()}" for r in refs]
    return "\n".join(lines)


_BIBTEX_ESCAPES = {c: "\\" + c for c in "&%$#_{}"} | {
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    "\\": r"\textbackslash{}",
}


def _bibtex_escape(value: str) -> str:
    return "".join(_BIBTEX_ESCAPES.get(c, c) for c in value)


def _fallback_entry(ref: Reference, accessed: str) -> str:
    fields = [("title", _bibtex_escape(ref.attribution or ref.weaver_id))]
    if ref.source_url:
        fields.append(("howpublished", "\\url{" + ref.source_url + "}"))
    note = f"Accessed {_bibtex_escape(accessed)}"
    citation = ref.citation.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/"):
        if citation.startswith(prefix):
            fields.append(("doi", citation[len(prefix) :]))
            break
    else:
        if citation:  # a reference that is not a DOI link is kept as written
            note = f"{_bibtex_escape(citation)} {note}"
    fields.append(("note", note))
    body = ",\n".join(f"  {name} = {{{value}}}" for name, value in fields)
    return f"@misc{{{ref.weaver_id},\n{body},\n}}"


def references_bibtex(refs: Iterable[Reference], *, braidworks_version: str, accessed: str) -> str:
    """Render references as a BibTeX file: one entry per source, then Braidworks itself.

    A source's own entry (from its provenance) is used as written; otherwise a ``@misc``
    entry is built from its attribution, URL and DOI. The key is the weaver id.
    """
    entries = [r.bibtex.strip() or _fallback_entry(r, accessed) for r in refs]
    entries.append(
        "@misc{braidworks,\n"
        "  title = {Braidworks},\n"
        f"  version = {{{_bibtex_escape(braidworks_version)}}},\n"
        "  url = {https://github.com/rafaelmdc/braidworks},\n"
        "}"
    )
    return "\n\n".join(entries) + "\n"
