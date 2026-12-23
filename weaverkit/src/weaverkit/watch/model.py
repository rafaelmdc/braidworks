"""The plain data the five parts pass along: a run, known answers, findings (#456).

Probe → Observation (``braidworks.core.observe``) and KnownAnswer → Detector(s) vs
Baseline → Finding → Classifier → Verdict → Sink(s). Each is a dataclass that round-trips
through JSON, so a run can be saved, compared and reported later.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

_SAFE = re.compile(r"[^\w .:/\[\]{}*\-()=,]")
_MAX_PATH = 120


def safe(text: str, limit: int = _MAX_PATH) -> str:
    """Upstream-controlled text (a field name, a header) cut to a plain alphabet and a
    length, and never a Markdown link: ``](`` is split, and backticks are dropped, so a
    value cannot leave a code span."""
    return _SAFE.sub("?", text)[:limit].replace("](", "] (")


#: A finding's severity: whether it can mean the source broke.
BREAKING = "breaking"
ADDITIVE = "additive"
NOTICE = "notice"
DATA = "data"  # upstream values moved; the structure held (log only)
TRANSIENT = "transient"


@dataclass(frozen=True)
class Run:
    """One watch run."""

    id: str
    date: str  # YYYY-MM-DD
    commit: str = ""
    trigger: str = "dispatch"  # schedule | dispatch | test

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Run:
        return cls(**data)


@dataclass(frozen=True)
class KnownAnswer:
    """One spec golden run live: a positive control (``miss`` false) or a negative one."""

    source: str
    backend: str
    capability: str
    input: dict[str, Any]
    miss: bool  # the source must answer no match
    status: str  # the WeaveStatus value it got
    passed: bool
    problems: tuple[str, ...] = ()  # the expected fields it did not produce
    errors: tuple[str, ...] = ()
    # a short digest of each expected field's value: whether it moved since the baseline,
    # without storing what it was
    digests: dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> str:
        """Which golden this is, the same across runs."""
        inputs = ",".join(f"{k}={v}" for k, v in sorted(self.input.items()))
        return f"{self.capability}({inputs})"[:200]

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["problems"], data["errors"] = list(self.problems), list(self.errors)
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> KnownAnswer:
        return cls(
            **{
                **data,
                "problems": tuple(data.get("problems", ())),
                "errors": tuple(data.get("errors", ())),
                "digests": dict(data.get("digests", {})),
            }
        )


@dataclass(frozen=True)
class Finding:
    """One thing a detector saw. ``path`` is a field path or an endpoint key, and
    ``detail`` is short: no upstream value is ever stored or shown."""

    source: str
    backend: str
    detector: str  # shape | known-answer | protocol | reachability
    kind: str  # removed, retyped, added, widened, answer-failed, all-missing, auth, ...
    severity: str  # breaking | additive | notice | transient
    key: str  # the endpoint (capability method host/path) or the golden
    path: str = ""
    detail: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        """Stable across runs, to tell a repeated finding from a new one."""
        return f"{self.source}:{self.backend}:{self.detector}:{self.kind}:{self.key}:{self.path}"

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Finding:
        return cls(**data)


@dataclass(frozen=True)
class Evidence:
    """Everything one run learned about one source's backend, for the detectors: its
    known answers, the answers' observations, and the extra signals (#456 step 2)."""

    source: str = ""
    backend: str = ""
    answers: tuple[KnownAnswer, ...] = ()
    observations: tuple[Any, ...] = ()  # braidworks.core.observe.Observation
    release: str = ""  # the provider's release or API version, if it publishes one
    api_definition: dict[str, Any] = field(default_factory=dict)  # the used operations
    errors: tuple[str, ...] = ()  # a signal that could not be read (short, ours)
