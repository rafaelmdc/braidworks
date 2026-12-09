"""Configurable fallback transforms applied before giving up on simple inputs.

The goal is to keep normalization strict while still allowing explicit,
review-safe rewrite rules such as stripping placeholder suffixes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .policy import WarningCode


@dataclass(frozen=True, slots=True)
class TransformRule:
    """One configurable affix-stripping rule."""

    name: str
    position: str
    tokens: tuple[str, ...]
    warnings: tuple[WarningCode, ...]


@dataclass(frozen=True, slots=True)
class AppliedTransform:
    """A transformed candidate generated from the original observed string."""

    rule_name: str
    transformed_name: str
    warnings: tuple[WarningCode, ...]


TRANSFORM_RULES = (
    TransformRule(
        name="strip_placeholder_suffix",
        position="suffix",
        tokens=("sp.", "spp."),
        warnings=(
            WarningCode.TRANSFORM_APPLIED,
            WarningCode.VAGUE_LABEL_DETECTED,
            WarningCode.PLACEHOLDER_LABEL_DETECTED,
        ),
    ),
)


# A strain, isolate or variety label after a binomial: "Inga rhynchocalyx strain BW9600".
# The binomial is tried as its own name; any hit stays review-only (#403).
_GENUS = re.compile(r"^[A-Z][a-z]+$")
_EPITHET = re.compile(r"^[a-z][a-z-]+$")


_STRAIN_MARKERS = {
    "strain", "str.", "isolate", "clone", "biovar", "bv.", "serovar", "sv.", "pv.",
    "atcc", "dsm", "nctc", "jcm", "cip", "lmg", "nbrc", "cect", "ccug",
}  # fmt: skip


def binomial_head(tokens: list[str]) -> str | None:
    """The binomial before a strain label, only when the rest clearly is one.

    A strain label starts with a marker word or culture collection, or carries a digit;
    a bare word ("Faecalibacterium prausnitzii gam") is left to fuzzy matching.
    """
    if len(tokens) < 3 or not (_GENUS.match(tokens[0]) and _EPITHET.match(tokens[1])):
        return None
    rest = tokens[2:]
    if rest[0].lower().rstrip(":") in _STRAIN_MARKERS or any(
        ch.isdigit() for token in rest for ch in token
    ):
        return f"{tokens[0]} {tokens[1]}"
    return None


def generate_transforms(name: str) -> list[AppliedTransform]:
    """Generate transformed variants using the configured rule set.

    The current implementation supports configurable token stripping on the
    prefix or suffix. It avoids hidden normalization changes by keeping these
    transforms as an explicit secondary stage.
    """

    stripped_name = name.strip()
    original_tokens = stripped_name.split()
    if not original_tokens:
        return []

    applied: list[AppliedTransform] = []
    seen_names: set[str] = set()

    for rule in TRANSFORM_RULES:
        if rule.position == "suffix":
            token = original_tokens[-1].lower()
            if token in rule.tokens and len(original_tokens) > 1:
                transformed_name = " ".join(original_tokens[:-1]).strip()
            else:
                continue
        elif rule.position == "prefix":
            token = original_tokens[0].lower()
            if token in rule.tokens and len(original_tokens) > 1:
                transformed_name = " ".join(original_tokens[1:]).strip()
            else:
                continue
        else:  # pragma: no cover - guarded by static rule definitions
            continue

        if transformed_name and transformed_name not in seen_names:
            seen_names.add(transformed_name)
            applied.append(
                AppliedTransform(
                    rule_name=rule.name,
                    transformed_name=transformed_name,
                    warnings=rule.warnings,
                )
            )

    head = binomial_head(original_tokens)
    if head and head not in seen_names:
        applied.append(
            AppliedTransform(
                rule_name="binomial_from_strain_label",
                transformed_name=head,
                warnings=(WarningCode.TRANSFORM_APPLIED,),
            )
        )

    return applied
