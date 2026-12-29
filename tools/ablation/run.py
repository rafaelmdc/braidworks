"""Run one ablation cell end to end: workspace, agent, probe, score (#398).

    python tools/ablation/run.py <condition> <source> \\
        --model claude-... [--answers DIR] [--runs DIR] [--wheelhouse DIR]

1. Build the workspace (`make_workspace.py`) and install its environment, in the sandbox.
2. Run Claude Code headless in the sandbox, under the protocol's caps. It logs in with a
   subscription token (`claude setup-token`); its home is empty, so no user settings,
   plugins, hooks, memory or MCP servers reach it. The transcript is saved as it streams.
3. Install the finished weaver in a fresh sandboxed environment and ask it for every
   known-answer input (`probe.py`); the answers stay outside the sandbox.
4. Score the observations (`score.py`) and write `run.json`.

A failure of the environment (install, network) is recorded as such, not as a result.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_workspace
import sandbox
import score as scoring

PRIVATE = Path.home() / "braidworks-ablation"
TOKEN_FILE = Path.home() / ".config" / "braidworks-ablation" / "oauth-token"
TIME_CAP_S = 60 * 60
# Tokens counted toward the cap: input + output + cache writes. Cache reads re-send the
# same context every turn and are recorded but not counted (protocol, #395).
TOKEN_CAP = 3_000_000
PROMPT = "Read TASK.md and build the weaver it describes, following your instructions."
ANSWER_FILES = {
    "hpa": "human_protein_atlas.json",
    "opentargets": "open_targets.json",
}


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def counted_tokens(usage: dict) -> int:
    return sum(
        int(usage.get(k) or 0)
        for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens")
    )


def usage_limited(result_event: dict | None) -> bool:
    """The subscription's usage limit stopped the run: an environment failure, rerun it."""
    if not result_event:
        return False
    text = str(result_event.get("result", "")).lower()
    return "hit your" in text and "limit" in text


def run_agent(argv: list[str], transcript: Path, *, env: dict, time_cap: float, token_cap: int):
    """Stream the agent's JSON events to ``transcript``; stop it at either cap."""
    started = time.monotonic()
    tokens, result, stop = 0, None, "finished"
    with (
        transcript.open("w", encoding="utf-8") as out,
        subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env
        ) as proc,
    ):
        assert proc.stdout is not None
        for line in proc.stdout:
            out.write(line)
            out.flush()
            try:
                event = json.loads(line)
            except ValueError:
                event = {}
            if event.get("type") == "assistant":
                tokens += counted_tokens(event.get("message", {}).get("usage", {}))
            elif event.get("type") == "result":
                result = event
            if tokens > token_cap:
                stop = "token cap"
            elif time.monotonic() - started > time_cap:
                stop = "time cap"
            if stop != "finished":
                proc.kill()
                break
        proc.wait()
    return {
        "stop": stop,
        "exit_code": proc.returncode,
        "wall_seconds": round(time.monotonic() - started, 1),
        "counted_tokens": tokens,
        "result_event": result,
    }


def _sandboxed(argv, *, rw, ro=None, tools=("uv",), timeout=900, cwd=None):
    # A near-empty environment: agent-written code must not see the host's variables.
    return subprocess.run(
        # Start in the first writable directory, which every call binds.
        sandbox.command(argv, rw=rw, ro=ro, tools=tools, cwd=cwd or next(iter(rw))),
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin"},
        timeout=timeout,
        check=False,
    )


def setup_scripts(weaver_dir: Path) -> list[str]:
    """The weaver's setup commands: console scripts named like the toolkit's `<pkg>-ensure`."""
    pyproject = weaver_dir / "pyproject.toml"
    if not pyproject.is_file():
        return []
    scripts = tomllib.loads(pyproject.read_text()).get("project", {}).get("scripts", {})
    return sorted(name for name in scripts if name.endswith("-ensure"))


def probe_and_score(run_dir: Path, condition: str, source: str, answers: dict, *, wheelhouse=None):
    """Install the finished weaver in a fresh sandboxed environment, probe it, score it."""
    work = run_dir / "workspace"
    outputs = list(make_workspace._task(source)["outputs"])
    ro = {"/wheels": wheelhouse} if wheelhouse else None
    probe_dir = run_dir / "probe"
    if probe_dir.exists():
        shutil.rmtree(probe_dir)
    probe_dir.mkdir()
    shutil.copyfile(HERE / "probe.py", probe_dir / "probe.py")
    queries = scoring.queries_for(answers, source, outputs)
    (probe_dir / "queries.json").write_text(json.dumps(queries, indent=1))
    weaver_dir = work / "weaver"
    if weaver_dir.is_dir():
        # Build from a writable copy (setuptools writes egg-info next to the source) and
        # ignore [tool.uv.sources]: the weaver is installed on its own, as a user would.
        pins = [f"braidworks-core=={make_workspace.CORE_VERSION}", "/probe/src"]
        links = ["--find-links", "/wheels"] if wheelhouse else []
        install = _sandboxed(
            ["sh", "-c", "cp -r /weaver /probe/src && uv venv -q /probe/.venv && "
             "uv pip install -q --no-sources --python /probe/.venv/bin/python "
             + " ".join(links + pins)],
            rw={"/probe": probe_dir}, ro={"/weaver": weaver_dir, **(ro or {})},
        )  # fmt: skip
        # A download source builds its data first, in the same sandbox, so it is there for
        # the probe: `braidworks setup --all` for what the weaver declares (a no-op for an
        # API source), and any `<package>-ensure` script a weaver ships on its own.
        commands = ["/probe/.venv/bin/braidworks setup --all --yes --accept-licence"]
        commands += [f"/probe/.venv/bin/{name}" for name in setup_scripts(weaver_dir)]
        commands.append(
            "/probe/.venv/bin/python /probe/probe.py /probe/queries.json /probe/observed.json"
        )
        probe = _sandboxed(
            ["sh", "-c", "export BRAIDWORKS_DATA_DIR=/probe/data && " + " && ".join(commands)],
            rw={"/probe": probe_dir}, ro={"/weaver": weaver_dir}, timeout=1800,
        )  # fmt: skip
        (probe_dir / "probe.log").write_text(
            install.stdout + install.stderr + probe.stdout + probe.stderr
        )
        observed_path = probe_dir / "observed.json"
        observed = (
            json.loads(observed_path.read_text())
            if install.returncode == 0 and observed_path.exists()
            else {"broken": "the weaver did not install: " + install.stderr[-1500:]}
        )
    else:
        observed = {"broken": "no weaver/ directory was produced"}
    return scoring.score(
        answers, observed, outputs,
        transcript=(run_dir / "transcript.jsonl").read_text(), condition=condition,
    )  # fmt: skip


def rescore(run_dir: Path, args) -> None:
    record = json.loads((run_dir / "run.json").read_text())
    if (record["condition"], record["source"]) != (args.condition, args.source):
        raise SystemExit(f"{run_dir} is {record['condition']} {record['source']}")
    answers = json.loads(_answers_path(args).read_text())
    record["score"] = probe_and_score(
        run_dir, args.condition, args.source, answers, wheelhouse=args.wheelhouse
    )
    record.setdefault("rescored", []).append(_now())
    (run_dir / "run.json").write_text(json.dumps(record, indent=1) + "\n")
    print(json.dumps({k: v for k, v in record["score"].items() if k != "per_pair"}, indent=1))


def _answers_path(args) -> Path:
    return args.answers / ANSWER_FILES.get(args.source, f"{args.source}.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("condition", choices=make_workspace.CONDITIONS)
    parser.add_argument("source")
    parser.add_argument("--model", required=True, help="pinned model id")
    parser.add_argument("--answers", type=Path, default=PRIVATE / "answers")
    parser.add_argument("--runs", type=Path, default=PRIVATE / "runs")
    parser.add_argument("--wheelhouse", type=Path, help="local wheels at the pinned versions")
    parser.add_argument(
        "--rescore", type=Path, metavar="RUN_DIR",
        help="probe and score an existing run again (after a harness fix); no agent call",
    )  # fmt: skip
    parser.add_argument(
        "--step-in-of", metavar="RUN_ID",
        help="this run restarts RUN_ID after an environment step-in (protocol #395)",
    )  # fmt: skip
    parser.add_argument("--step-in-reason", help="why the environment needed a step-in")
    parser.add_argument(
        "--budget-usd",
        type=float,
        default=50.0,
        help="backstop cap on the reported (reference) cost",
    )
    args = parser.parse_args()
    if bool(args.step_in_of) != bool(args.step_in_reason):
        parser.error("--step-in-of and --step-in-reason go together")
    if args.rescore:
        rescore(args.rescore, args)
        return
    token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or (
        TOKEN_FILE.read_text().strip() if TOKEN_FILE.is_file() else ""
    )
    if not token:
        raise SystemExit(
            "no login: run `claude setup-token` and put the token in "
            f"{TOKEN_FILE} (chmod 600), or set CLAUDE_CODE_OAUTH_TOKEN"
        )

    answers = json.loads(_answers_path(args).read_text())
    run_id = f"{args.source}-{args.condition}-{datetime.datetime.now(datetime.UTC):%Y%m%d-%H%M%S}"
    run_dir = args.runs / run_id
    work = run_dir / "workspace"
    manifest = make_workspace.make_workspace(
        args.condition, args.source, work, find_links="/wheels" if args.wheelhouse else None
    )
    ro = {"/wheels": args.wheelhouse} if args.wheelhouse else None
    record = {"run_id": run_id, "condition": args.condition, "source": args.source,
              "model": args.model, "started": _now(), "workspace_manifest": manifest}  # fmt: skip
    if args.step_in_of:
        record["step_in"] = {"of": args.step_in_of, "reason": args.step_in_reason}

    sync = _sandboxed(["uv", "sync"], rw={"/work": work}, ro=ro)
    (run_dir / "setup.log").write_text(sync.stdout + sync.stderr)
    if sync.returncode != 0:
        record.update(outcome="environment failure", stage="workspace install")
        (run_dir / "run.json").write_text(json.dumps(record, indent=1) + "\n")
        raise SystemExit(f"{run_id}: workspace install failed; see setup.log")

    env = {"CLAUDE_CODE_OAUTH_TOKEN": token, "PATH": "/usr/bin"}
    agent_argv = sandbox.command(
        ["claude", "-p", PROMPT, "--model", args.model, "--strict-mcp-config",
         "--output-format", "stream-json", "--verbose", "--dangerously-skip-permissions",
         "--append-system-prompt-file", "/work/CLAUDE.md", "--no-session-persistence",
         "--max-budget-usd", str(args.budget_usd)],
        rw={"/work": work}, ro=ro, tools=("uv", "claude"),
    )  # fmt: skip
    record["agent"] = run_agent(
        agent_argv, run_dir / "transcript.jsonl", env=env, time_cap=TIME_CAP_S, token_cap=TOKEN_CAP
    )
    if usage_limited(record["agent"]["result_event"]):
        record.update(outcome="environment failure", stage="usage limit")
        (run_dir / "run.json").write_text(json.dumps(record, indent=1) + "\n")
        raise SystemExit(f"{run_id}: stopped by the usage limit; rerun this cell later")

    record["score"] = probe_and_score(
        run_dir, args.condition, args.source, answers, wheelhouse=args.wheelhouse
    )
    record["finished"] = _now()
    (run_dir / "run.json").write_text(json.dumps(record, indent=1) + "\n")
    summary = {k: v for k, v in record["score"].items() if k != "per_pair"}
    print(json.dumps({"run_id": run_id, "agent": {k: v for k, v in record["agent"].items()
                      if k != "result_event"}, "score": summary}, indent=1))  # fmt: skip


if __name__ == "__main__":
    main()
