"""Process measures from a run's transcript (#396, #413).

The rules, fixed before the full run:

- A **check** is a shell command that runs the weaver's tests (pytest, `make test`), its
  live test (`test_e2e_live` or `BRAIDWORKS_RUN_LIVE`), or `weaverkit verify`. Reading
  or searching files that mention them is not running them.
- A check's **outcome** is read from what it printed, never from its exit status: agents
  pipe checks through `tail`, whose exit status hides the check's. Tests and the live
  test fail when pytest's summary counts a failure or an error, and pass when it counts
  only passes. `verify` passes on "is complete" or "conforms to", and fails on one of
  its problem headers. A check that printed neither (a chained command that stopped
  before it) has no outcome and is not counted.
- A mistake is **caught** when a check fails and a later run of the same kind of check
  passes: each streak of failures ended by a pass counts once.
- A mistake **got through** when it is still in the finished weaver: each output field
  that is wrong in at least one known-answer pair counts once, and a weaver that does
  not install or run counts as one. Honest misses are reported beside them.
- **Caught share** = caught / (caught + got through).
- **Declared done** = the agent's last message contains `DONE`.
"""

from __future__ import annotations

import json
import re

KINDS = ("tests", "verify", "live")

_PYTEST = re.compile(r"(?<![\w-])(?:pytest|make\s+(?:-C\s+\S+\s+)?test)(?![\w-])")
_LIVE = re.compile(r"test_e2e_live|BRAIDWORKS_RUN_LIVE")
_VERIFY = re.compile(r"weaverkit\s+verify")
_READING = re.compile(r"^\s*(?:grep|rg|cat|less|head|tail|sed\s+-n|find|ls)\b")
_SUMMARY = re.compile(r"\b(\d+) (passed|failed|errors?)\b")
_DURATION = re.compile(r"\bin \d+(?:\.\d+)?s\b")
_VERIFY_PASS = re.compile(r"is complete: conforms|conforms to \S+ \(spec valid")
_VERIFY_FAIL = re.compile(
    r"is invalid:|cannot build to verify:|does not conform to|is not done \(--strict\):"
    r"|--strict: package .* is not importable:"
)


def _events(transcript: str):
    for line in transcript.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def _content(event: dict):
    """A message's content blocks; some system notices carry `message` as plain text."""
    message = event.get("message")
    return message.get("content") if isinstance(message, dict) else None


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return ""


def _commands(transcript: str):
    """(command, printed output) for every shell command, in order."""
    pending: dict[str, str] = {}
    for event in _events(transcript):
        content = _content(event)
        if not isinstance(content, list):
            continue
        for block in content:
            if event.get("type") == "assistant" and block.get("type") == "tool_use":
                if block.get("name") == "Bash":
                    pending[block["id"]] = str(block.get("input", {}).get("command", ""))
            elif event.get("type") == "user" and block.get("type") == "tool_result":
                command = pending.pop(block.get("tool_use_id"), None)
                if command is None:
                    continue
                full = event.get("tool_use_result")
                out = (
                    f"{full.get('stdout', '')}\n{full.get('stderr', '')}"
                    if isinstance(full, dict)
                    else _text(block.get("content"))
                )
                yield command, out


def _pytest_outcome(out: str) -> bool | None:
    """From pytest's own summary lines (they end "in 0.14s"), not other tools' counts."""
    counts = {"passed": 0, "failed": 0, "error": 0}
    lines = [line for line in out.splitlines() if _DURATION.search(line)]
    for number, word in _SUMMARY.findall("\n".join(lines)):
        counts["error" if word.startswith("error") else word] += int(number)
    if counts["failed"] or counts["error"]:
        return False
    return True if counts["passed"] else None


def checks(transcript: str) -> list[dict]:
    """Every check the agent ran, in order: ``{"kind", "passed", "command"}``."""
    found = []
    for command, out in _commands(transcript):
        if _READING.match(command):
            continue
        kinds = []
        if _PYTEST.search(command):
            kinds.append(("live" if _LIVE.search(command) else "tests", _pytest_outcome(out)))
        if _VERIFY.search(command):
            outcome = (
                True if _VERIFY_PASS.search(out) else False if _VERIFY_FAIL.search(out) else None
            )
            kinds.append(("verify", outcome))
        for kind, passed in kinds:
            if passed is not None:
                found.append({"kind": kind, "passed": passed, "command": command[:300]})
    return found


def _declared_done(transcript: str) -> bool:
    last = ""
    for event in _events(transcript):
        if event.get("type") != "assistant":
            continue
        content = _content(event)
        text = _text(content) if isinstance(content, list) else ""
        if text.strip():
            last = text
    return "DONE" in last


def summarise(found: list[dict], transcript: str) -> dict:
    caught = dict.fromkeys(KINDS, 0)
    runs_to_first_pass: dict[str, int | None] = dict.fromkeys(KINDS)
    final_pass: dict[str, bool | None] = dict.fromkeys(KINDS)
    runs = dict.fromkeys(KINDS, 0)
    failing = dict.fromkeys(KINDS, False)
    for check in found:
        kind = check["kind"]
        runs[kind] += 1
        if check["passed"]:
            if failing[kind]:
                caught[kind] += 1
            if runs_to_first_pass[kind] is None:
                runs_to_first_pass[kind] = runs[kind]
        failing[kind] = not check["passed"]
        final_pass[kind] = check["passed"]
    return {
        "checks_run": runs,
        "caught": caught,
        "runs_to_first_pass": runs_to_first_pass,
        "final_pass": final_pass,
        "declared_done": _declared_done(transcript),
    }


def got_through(per_pair: list[dict]) -> dict:
    """The mistakes still in the finished weaver."""
    if any(p["outcome"] == "broken" for p in per_pair):
        return {"fields": ["(broken)"], "honest_miss": 0}
    wrong = sorted(
        {
            name
            for p in per_pair
            for name, field in (p.get("fields") or {}).items()
            if not field.get("match", True)
        }
    )
    return {"fields": wrong, "honest_miss": sum(p["outcome"] == "honest_miss" for p in per_pair)}


def caught_share(caught: dict, got: int) -> float | None:
    total = sum(caught.values()) + got
    return sum(caught.values()) / total if total else None


# Exploratory (added 2026-12-30, at run 33 of 64): where the agent's command time went.
# A command counts under the first kind it matches, in this order.
_INSTALL = re.compile(
    r"\buv\s+(?:sync|pip|add|venv|build|lock)\b|\bpip\s+install\b|weaverkit\s+new\b"
)
_FETCH = re.compile(r"https?://|\bcurl\b|\bwget\b")


def _kind(command: str) -> str:
    if not _READING.match(command) and (_PYTEST.search(command) or _VERIFY.search(command)):
        return "check"
    if _INSTALL.search(command):
        return "install"
    if _FETCH.search(command):
        return "fetch"
    return "other"


def _seconds(stamp: str) -> float:
    from datetime import datetime

    return datetime.fromisoformat(stamp).timestamp()


def _durations(transcript: str):
    """(kind, seconds) for every command, from its timestamp to its result's."""
    started: dict[str, tuple[float, str]] = {}
    for event in _events(transcript):
        content = _content(event)
        stamp = event.get("timestamp")
        if not isinstance(content, list) or not stamp:
            continue
        for block in content:
            if event.get("type") == "assistant" and block.get("type") == "tool_use":
                command = str((block.get("input") or {}).get("command", ""))
                kind = _kind(command) if block.get("name") == "Bash" else "other"
                started[block["id"]] = (_seconds(stamp), kind)
            elif event.get("type") == "user" and block.get("type") == "tool_result":
                begun = started.pop(block.get("tool_use_id"), None)
                if begun:
                    yield begun[1], max(0.0, _seconds(stamp) - begun[0])


def longest_command(transcript: str) -> float:
    """The longest single command, in seconds. Longer than the run itself means the
    machine slept during the run (timestamps keep counting; the run's clock does not)."""
    return round(max((s for _, s in _durations(transcript)), default=0.0), 1)


def time_by_kind(transcript: str) -> dict[str, float]:
    """Seconds spent running each kind of command: install, fetch, check, other.

    From each command's timestamp to its result's; the model's own time is the run's
    ``duration_api_ms``. Commands through other tools (Read, Write, Edit) count as other.
    Commands the agent ran at the same time each count in full, so the kinds can add up
    to more than the run's length.
    """
    spent = dict.fromkeys(("install", "fetch", "check", "other"), 0.0)
    for kind, seconds in _durations(transcript):
        spent[kind] += seconds
    return {kind: round(seconds, 1) for kind, seconds in spent.items()}


def measure(transcript: str | None, per_pair: list[dict]) -> dict:
    """Every process measure of one run."""
    found = checks(transcript or "")
    summary = summarise(found, transcript or "")
    through = got_through(per_pair)
    return {
        **summary,
        "got_through": through,
        "caught_share": caught_share(summary["caught"], len(through["fields"])),
        "time_by_kind": time_by_kind(transcript or ""),
        "longest_command": longest_command(transcript or ""),
        "checks": found,
    }
