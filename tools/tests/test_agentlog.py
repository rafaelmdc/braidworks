"""Agent session log: metrics come out right and the hook never fails a session."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agentlog


def entry(kind, ts, **kw):
    return {"type": kind, "timestamp": ts, "sessionId": "s1", **kw}


def user(ts, content, **kw):
    return entry("user", ts, message={"role": "user", "content": content}, **kw)


def assistant(ts, mid, model, out, content=None):
    return entry(
        "assistant",
        ts,
        message={
            "id": mid,
            "model": model,
            "content": content or [],
            "usage": {
                "input_tokens": 10,
                "output_tokens": out,
                "cache_read_input_tokens": 100,
                "cache_creation_input_tokens": 5,
            },
        },
    )


TRANSCRIPT = [
    entry("ai-title", None, aiTitle="Fix the thing"),
    user("2026-12-06T10:00:00Z", "please fix the thing", cwd="/nowhere", gitBranch="main"),
    assistant(
        "2026-12-06T10:00:05Z",
        "m1",
        "claude-opus-5-5",
        50,
        [{"type": "tool_use", "name": "Bash", "input": {}}],
    ),
    # second block of the same streamed message: usage must not double count
    assistant(
        "2026-12-06T10:00:06Z",
        "m1",
        "claude-opus-5-5",
        50,
        [{"type": "tool_use", "name": "Edit", "input": {}}],
    ),
    user("2026-12-06T10:00:07Z", [{"type": "tool_result", "content": "ok"}]),
    user("2026-12-06T10:01:00Z", [{"type": "text", "text": "[Request interrupted by user]"}]),
    user("2026-12-06T10:02:00Z", "<command-name>/clear</command-name>"),
    user("2026-12-06T10:03:00Z", "meta", isMeta=True),
    user("2026-12-06T10:04:00Z", [{"type": "text", "text": "no, do it differently"}]),
    assistant("2026-12-06T10:30:00Z", "m2", "claude-haiku-5-5", 7),
    entry("pr-link", "2026-12-06T10:30:01Z", prNumber="12"),
    entry(
        "cost-state",
        None,
        totalCostUSD="1.5",
        totalAPIDuration="120000",
        totalLinesAdded="40",
        totalLinesRemoved="3",
    ),
]


class AgentLogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.project = self.tmp / "project"
        self.project.mkdir()
        self.transcript = self.project / "s1.jsonl"
        self.transcript.write_text("".join(json.dumps(e) + "\n" for e in TRANSCRIPT))
        sub = self.project / "s1" / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-x.jsonl").write_text("{}\n")
        (sub / "agent-x.meta.json").write_text(
            json.dumps({"agentType": "Explore", "description": "look", "model": "haiku"})
        )
        self.archive = self.tmp / "archive"
        env = mock.patch.dict(os.environ, {"BRAIDWORKS_AGENT_LOG_DIR": str(self.archive)})
        env.start()
        self.addCleanup(env.stop)

    def test_summary_metrics(self):
        s = agentlog.summarize(self.transcript, self.project / "s1")
        self.assertEqual(s["title"], "Fix the thing")
        self.assertEqual(s["wall_minutes"], 30.0)
        self.assertEqual(s["user_prompts"], 2)
        self.assertEqual(s["interrupts"], 1)
        self.assertEqual(s["tools"], {"Bash": 1, "Edit": 1})
        self.assertEqual(s["models"]["claude-opus-5-5"]["output_tokens"], 50)
        self.assertEqual(s["output_tokens"], 57)
        self.assertEqual(s["cost_usd"], 1.5)
        self.assertEqual(s["api_minutes"], 2.0)
        self.assertEqual(s["lines_added"], 40)
        self.assertEqual(s["prs"], ["12"])
        self.assertEqual(s["first_prompt"], "please fix the thing")
        self.assertEqual(s["subagents"][0]["type"], "Explore")

    def test_record_archives_and_upserts(self):
        payload = json.dumps({"transcript_path": str(self.transcript), "reason": "exit"})
        for _ in range(2):  # a resumed session ends twice: one index row
            with mock.patch("sys.stdin", io.StringIO(payload)):
                self.assertEqual(agentlog.main(["record"]), 0)
        rows = agentlog._read_jsonl(self.archive / "index.jsonl")
        self.assertEqual([r["session_id"] for r in rows], ["s1"])
        self.assertEqual(rows[0]["end_reason"], "exit")
        self.assertTrue((self.archive / "sessions/s1/transcript.jsonl").exists())
        self.assertTrue((self.archive / "sessions/s1/extra/subagents/agent-x.jsonl").exists())

    def test_record_never_fails(self):
        with mock.patch("sys.stdin", io.StringIO("not json")):
            self.assertEqual(agentlog.main(["record"]), 0)
        self.assertIn("record", (self.archive / "errors.log").read_text())

    def test_sync_skips_unchanged(self):
        with mock.patch.object(agentlog, "project_transcript_dir", return_value=self.project):
            self.assertEqual(agentlog.sync(self.project, self.archive), ["s1"])
            self.assertEqual(agentlog.sync(self.project, self.archive), [])

    def test_annotations_survive_rerecording(self):
        agentlog.archive_session(self.transcript, self.archive)
        with redirect_stdout(io.StringIO()):
            agentlog.main(["annotate", "s", "--task", "fix", "--intervention", "wrong file"])
        agentlog.archive_session(self.transcript, self.archive)
        out = self.tmp / "out.tsv"
        with redirect_stdout(io.StringIO()):
            agentlog.main(["export", str(out)])
        header, row = out.read_text().splitlines()
        values = dict(zip(header.split("\t"), row.split("\t")))
        self.assertEqual(values["task"], "fix")
        self.assertEqual(values["interventions"], "wrong file")
        self.assertEqual(values["prs"], "12")


if __name__ == "__main__":
    unittest.main()
