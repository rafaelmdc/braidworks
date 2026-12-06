"""Archive agent sessions and record what each one cost and did (issue #390).

Evidence for the practice paper: every Claude Code session on this repository is
copied out of ``~/.claude/projects`` (which deletes transcripts after 30 days by
default) into an archive outside git, with a one-line summary per session.

Archive layout (``$BRAIDWORKS_AGENT_LOG_DIR``, default ``~/braidworks-agent-logs``)::

    sessions/<session_id>/transcript.jsonl   raw transcript
    sessions/<session_id>/extra/...          subagent transcripts, tool results
    index.jsonl                              one summary per session (rewritten on update)
    annotations.jsonl                        human notes, append-only, never overwritten
    errors.log                               hook failures (hooks never block a session)

Commands::

    agentlog.py record          hook mode: read the SessionEnd payload on stdin
    agentlog.py sync            archive every new or changed transcript of this project
    agentlog.py annotate ID ... add task / issue / outcome / intervention notes
    agentlog.py list            print a short table
    agentlog.py export OUT.tsv  index merged with annotations, for analysis

Standard library only, so the hook runs with plain ``python3`` and no venv.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import traceback
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

CO_AUTHOR = "co-authored-by: claude"
INTERRUPT = "[request interrupted by user"


def archive_root() -> Path:
    root = os.environ.get("BRAIDWORKS_AGENT_LOG_DIR") or "~/braidworks-agent-logs"
    path = Path(root).expanduser()
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def project_transcript_dir(cwd: Path) -> Path:
    """Where Claude Code keeps this project's transcripts."""
    slug = str(cwd.resolve()).replace("/", "-")
    return Path("~/.claude/projects").expanduser() / slug


# --------------------------------------------------------------------------- summary


def _user_kind(entry: dict) -> str:
    """'prompt', 'interrupt', 'tool_result' or 'meta' for a user transcript entry."""
    if entry.get("isMeta"):
        return "meta"
    content = entry.get("message", {}).get("content")
    if isinstance(content, str):
        text = content
    else:
        parts = content or []
        if parts and all(p.get("type") == "tool_result" for p in parts):
            return "tool_result"
        text = " ".join(p.get("text", "") for p in parts if p.get("type") == "text")
    if text.strip().lower().startswith(INTERRUPT):
        return "interrupt"
    if text.lstrip().startswith(("<command-", "<local-command", "<system-reminder")):
        return "meta"
    return "prompt"


def _prompt_text(entry: dict) -> str:
    content = entry.get("message", {}).get("content")
    if isinstance(content, str):
        return content
    return " ".join(p.get("text", "") for p in content or [] if p.get("type") == "text")


def summarize(transcript: Path, extra_dir: Path | None = None) -> dict:
    """Metrics for one session, computed from its transcript alone (plus git)."""
    first_ts = last_ts = None
    title = first_prompt = None
    cwd = branch = version = None
    models: dict[str, Counter] = defaultdict(Counter)
    seen_messages: set[str] = set()
    users: Counter = Counter()
    tools: Counter = Counter()
    prs: set[str] = set()
    cost: dict = {}

    with transcript.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = entry.get("type")
            ts = entry.get("timestamp")
            if ts:
                first_ts = first_ts or ts
                last_ts = ts
            cwd = cwd or entry.get("cwd")
            branch = branch or entry.get("gitBranch")
            version = entry.get("version") or version
            if kind == "ai-title":
                title = entry.get("aiTitle") or title
            elif kind == "pr-link" and entry.get("prNumber"):
                prs.add(str(entry["prNumber"]))
            elif kind == "cost-state":
                cost = entry
            elif kind == "user" and not entry.get("isSidechain"):
                k = _user_kind(entry)
                users[k] += 1
                if k == "prompt" and first_prompt is None:
                    first_prompt = _prompt_text(entry).strip()
            elif kind == "assistant":
                msg = entry.get("message", {})
                content = msg.get("content") or []
                for part in content if isinstance(content, list) else []:
                    if part.get("type") == "tool_use":
                        tools[part.get("name", "?")] += 1
                # Streaming writes one entry per content block with the same usage;
                # count each API message once.
                mid = msg.get("id") or entry.get("requestId") or entry.get("uuid")
                if mid in seen_messages:
                    continue
                seen_messages.add(mid)
                usage = msg.get("usage") or {}
                bucket = models[msg.get("model") or "unknown"]
                bucket["messages"] += 1
                for key in (
                    "input_tokens",
                    "output_tokens",
                    "cache_read_input_tokens",
                    "cache_creation_input_tokens",
                ):
                    bucket[key] += int(usage.get(key) or 0)

    subagents = []
    if extra_dir and (extra_dir / "subagents").is_dir():
        for meta in sorted((extra_dir / "subagents").glob("*.meta.json")):
            try:
                info = json.loads(meta.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            subagents.append(
                {
                    "type": info.get("agentType"),
                    "description": info.get("description"),
                    "model": info.get("pickedEffortModel") or info.get("model"),
                }
            )

    summary = {
        "session_id": transcript.stem,
        "title": title,
        "start": first_ts,
        "end": last_ts,
        "wall_minutes": _minutes(first_ts, last_ts),
        "cwd": cwd,
        "branch": branch,
        "claude_code_version": version,
        "models": {m: dict(c) for m, c in models.items() if m != "<synthetic>"},
        "output_tokens": sum(c["output_tokens"] for c in models.values()),
        "cost_usd": _float(cost.get("totalCostUSD")),
        "api_minutes": _ms_to_min(cost.get("totalAPIDuration")),
        "lines_added": _int(cost.get("totalLinesAdded")),
        "lines_removed": _int(cost.get("totalLinesRemoved")),
        "user_prompts": users["prompt"],
        "interrupts": users["interrupt"],
        "tool_calls": sum(tools.values()),
        "tools": dict(tools.most_common()),
        "subagents": subagents,
        "prs": sorted(prs, key=int),
        "first_prompt": (first_prompt or "")[:500],
    }
    summary["commits"] = _commits(cwd, first_ts, last_ts)
    return summary


def _commits(cwd: str | None, start: str | None, end: str | None) -> list[dict]:
    """Commits made in the repository during the session window."""
    if not (cwd and start and end and Path(cwd).is_dir()):
        return []
    try:
        out = subprocess.run(
            [
                "git",
                "-C",
                cwd,
                "log",
                "--all",
                f"--since={start}",
                f"--until={end}",
                "--format=%H%x1f%s%x1f%b%x1e",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    commits = []
    for record in out.split("\x1e"):
        fields = record.strip().split("\x1f")
        if len(fields) < 2:
            continue
        sha, subject, body = (fields + [""])[:3]
        commits.append({"sha": sha[:12], "subject": subject, "claude": CO_AUTHOR in body.lower()})
    return commits


def _minutes(a: str | None, b: str | None) -> float | None:
    if not (a and b):
        return None
    delta = datetime.fromisoformat(b) - datetime.fromisoformat(a)
    return round(delta.total_seconds() / 60, 1)


def _float(v) -> float | None:
    try:
        return round(float(v), 4)
    except (TypeError, ValueError):
        return None


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _ms_to_min(v) -> float | None:
    f = _float(v)
    return None if f is None else round(f / 60000, 1)


# --------------------------------------------------------------------------- archive


def archive_session(transcript: Path, root: Path, reason: str | None = None) -> dict:
    """Copy a transcript (and its sibling directory) and upsert its summary."""
    session_id = transcript.stem
    dest = root / "sessions" / session_id
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(transcript, dest / "transcript.jsonl")
    sibling = transcript.with_suffix("")
    if sibling.is_dir():
        shutil.copytree(sibling, dest / "extra", dirs_exist_ok=True)
    summary = summarize(transcript, sibling if sibling.is_dir() else None)
    summary["end_reason"] = reason
    summary["archived_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    _upsert(root / "index.jsonl", summary)
    return summary


def _upsert(index: Path, summary: dict) -> None:
    rows = _read_jsonl(index)
    rows = [r for r in rows if r.get("session_id") != summary["session_id"]]
    rows.append(summary)
    rows.sort(key=lambda r: r.get("start") or "")
    tmp = index.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    tmp.replace(index)


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def sync(project_dir: Path, root: Path) -> list[str]:
    """Archive transcripts that are new or changed since their last copy."""
    done = []
    for transcript in sorted(project_dir.glob("*.jsonl")):
        copy = root / "sessions" / transcript.stem / "transcript.jsonl"
        if copy.exists() and copy.stat().st_size == transcript.stat().st_size:
            continue
        archive_session(transcript, root, reason="sync")
        done.append(transcript.stem)
    return done


# --------------------------------------------------------------------------- commands


def cmd_record(args) -> int:
    root = archive_root()
    try:
        payload = json.load(sys.stdin)
        transcript = Path(payload["transcript_path"]).expanduser()
        if transcript.exists():
            archive_session(transcript, root, reason=payload.get("reason"))
    except Exception:  # noqa: BLE001 - a logging hook must never break a session
        with (root / "errors.log").open("a") as fh:
            fh.write(f"{datetime.now(UTC).isoformat()} record\n{traceback.format_exc()}\n")
    return 0


def cmd_sync(args) -> int:
    root = archive_root()
    try:
        cwd = Path(args.project or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
        done = sync(project_transcript_dir(cwd), root)
        if not args.quiet:
            print(f"archived {len(done)} session(s) to {root}")
    except Exception:
        with (root / "errors.log").open("a") as fh:
            fh.write(f"{datetime.now(UTC).isoformat()} sync\n{traceback.format_exc()}\n")
        if not args.quiet:
            raise
    return 0


def cmd_annotate(args) -> int:
    root = archive_root()
    ids = [r["session_id"] for r in _read_jsonl(root / "index.jsonl")]
    matches = [i for i in ids if i.startswith(args.session)]
    if len(matches) != 1:
        sys.exit(f"session prefix {args.session!r} matches {len(matches)} sessions")
    note = {
        "session_id": matches[0],
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        **{
            k: v
            for k in ("task", "issue", "outcome", "intervention", "note")
            if (v := getattr(args, k))
        },
    }
    with (root / "annotations.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(note) + "\n")
    print(f"annotated {matches[0]}")
    return 0


def _last(notes: list[dict], key: str):
    return next((n[key] for n in reversed(notes) if key in n), None)


def _merged(root: Path) -> list[dict]:
    notes: dict[str, list[dict]] = defaultdict(list)
    for n in _read_jsonl(root / "annotations.jsonl"):
        notes[n["session_id"]].append(n)
    rows = []
    for r in _read_jsonl(root / "index.jsonl"):
        ns = notes.get(r["session_id"], [])
        commits = r.get("commits") or []
        rows.append(
            {
                "session_id": r["session_id"],
                "start": r.get("start"),
                "wall_minutes": r.get("wall_minutes"),
                "api_minutes": r.get("api_minutes"),
                "title": r.get("title"),
                "models": ",".join(sorted(r.get("models") or {})),
                "output_tokens": r.get("output_tokens"),
                "cost_usd": r.get("cost_usd"),
                "user_prompts": r.get("user_prompts"),
                "interrupts": r.get("interrupts"),
                "tool_calls": r.get("tool_calls"),
                "subagents": len(r.get("subagents") or []),
                "lines_added": r.get("lines_added"),
                "lines_removed": r.get("lines_removed"),
                "commits": len(commits),
                "claude_commits": sum(c["claude"] for c in commits),
                "prs": ",".join(r.get("prs") or []),
                "task": _last(ns, "task"),
                "issue": _last(ns, "issue"),
                "outcome": _last(ns, "outcome"),
                "interventions": " | ".join(n["intervention"] for n in ns if "intervention" in n),
                "notes": " | ".join(n["note"] for n in ns if "note" in n),
            }
        )
    return rows


def cmd_list(args) -> int:
    for r in _merged(archive_root()):
        cost = "cost ?" if r["cost_usd"] is None else f"${r['cost_usd']:.2f}"
        print(
            f"{r['session_id'][:8]}  {(r['start'] or '')[:10]}  "
            f"{r['wall_minutes'] or 0:>7.0f}m  "
            f"{cost:>8}  "
            f"{r['user_prompts']:>3}p {r['interrupts']:>2}i  "
            f"{r['commits']:>3}c  {r['title'] or r['task'] or ''}"
        )
    return 0


def cmd_export(args) -> int:
    rows = _merged(archive_root())
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=list(rows[0]) if rows else ["session_id"], delimiter="\t"
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {len(rows)} sessions to {args.out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("record", help="hook mode: SessionEnd payload on stdin").set_defaults(
        func=cmd_record
    )
    p = sub.add_parser("sync", help="archive new or changed transcripts")
    p.add_argument("--project", help="project directory (default: $CLAUDE_PROJECT_DIR or cwd)")
    p.add_argument("--quiet", action="store_true", help="no output, never fail (hook mode)")
    p.set_defaults(func=cmd_sync)
    p = sub.add_parser("annotate", help="add human notes to a session")
    p.add_argument("session", help="session id or unique prefix")
    for flag in ("task", "issue", "outcome", "intervention", "note"):
        p.add_argument(f"--{flag}")
    p.set_defaults(func=cmd_annotate)
    sub.add_parser("list", help="short table of archived sessions").set_defaults(func=cmd_list)
    p = sub.add_parser("export", help="write index + annotations as TSV")
    p.add_argument("out")
    p.set_defaults(func=cmd_export)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
