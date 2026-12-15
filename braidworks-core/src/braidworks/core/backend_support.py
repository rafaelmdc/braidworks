"""Small shared pieces a backend's ``fetch`` can use (#449).

Not a new contract: a backend still implements :class:`~braidworks.core.BackendBase`.
:func:`answer_each` does the part every per-input lookup repeats: look each distinct
input up once, keep the input order, and turn "nothing found" and a failure for one
input into the standard records, so every source reports them the same way.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass, field
from typing import Any

from braidworks.core.records import LookupRecord


@dataclass(frozen=True)
class Answer:
    """What a lookup found for one input: its fields, and any limits worth saying."""

    values: dict[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()


def answer_each(
    queries: Sequence[dict[str, Any]],
    *,
    key: Callable[[dict[str, Any]], Hashable],
    lookup: Callable[[Any], Answer | None],
) -> list[LookupRecord]:
    """One record per query, in order; ``lookup`` runs once per distinct ``key``.

    ``lookup`` returns an :class:`Answer`, or ``None`` when the source holds nothing for
    that input (a miss, not an error). An exception fails only that input, as an error
    record, so one bad row never hides the rest of the batch.
    """
    answers: dict[Hashable, LookupRecord] = {}
    out = []
    for query in queries:
        k = key(query)
        if k not in answers:
            try:
                found = lookup(k)
            except Exception as exc:  # noqa: BLE001 - one input's failure is that input's error
                answers[k] = LookupRecord(query=query, error=f"{type(exc).__name__}: {exc}")
            else:
                answers[k] = (
                    LookupRecord(query=query)
                    if found is None
                    else LookupRecord(
                        query=query, found=True, values=dict(found.values), warnings=found.warnings
                    )
                )
        record = answers[k]
        out.append(
            LookupRecord(
                query=query,
                found=record.found,
                values=dict(record.values),
                error=record.error,
                warnings=record.warnings,
            )
        )
    return out
