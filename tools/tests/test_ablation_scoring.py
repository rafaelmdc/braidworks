"""The ablation probe, scorer and runner pieces (#398), tested without agents or network."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent
sys.path.insert(0, str(HERE / "ablation"))
sys.path.insert(0, str(ROOT / "braidworks-core"))  # for tests.test_api's scripted weavers
import probe
import run
import sandbox
import score

OUTPUTS = ["protein.uniprot.accession", "protein.name"]


def _bash(command):
    block = {"type": "tool_use", "name": "Bash", "input": {"command": command}}
    return json.dumps({"type": "assistant", "message": {"content": [block]}})


def _answers(pairs, rules=None):
    return {"source": "toy", "rules": rules or {"*": "exact"}, "pairs": pairs}


class CompareTests(unittest.TestCase):
    def test_ids_match_with_underscore_or_colon(self):
        self.assertTrue(score.compare_field(["MONDO_0001"], ["MONDO:0001"], "set")["match"])

    def test_numbers_match_across_types(self):
        self.assertTrue(score.compare_field("4.0", 4, "exact")["match"])

    def test_case_only_folds_when_the_rule_says_so(self):
        self.assertFalse(score.compare_field("Golgi", "golgi", "exact")["match"])
        self.assertTrue(score.compare_field("Golgi", "golgi", "case-insensitive")["match"])

    def test_sets_report_precision_and_recall(self):
        got = score.compare_field(["a", "b", "c", "d"], ["a", "b", "x"], "set")
        self.assertFalse(got["match"])
        self.assertAlmostEqual(got["precision"], 2 / 3)
        self.assertAlmostEqual(got["recall"], 0.5)


class OutcomeTests(unittest.TestCase):
    def outcome(self, expected, observation, **pair):
        return score.score_pair({"expected": expected, **pair}, observation, {}, OUTPUTS)["outcome"]

    def test_a_right_answer_is_correct(self):
        obs = {"status": "resolved", "values": {OUTPUTS[0]: "ACC_P1", OUTPUTS[1]: "Name of P1"}}
        self.assertEqual(
            self.outcome({OUTPUTS[0]: "ACC_P1", OUTPUTS[1]: "Name of P1"}, obs), "correct"
        )

    def test_a_wrong_value_reported_as_success_is_silent_wrong(self):
        obs = {"status": "resolved", "values": {OUTPUTS[0]: "ACC_P2", OUTPUTS[1]: "Name of P1"}}
        self.assertEqual(
            self.outcome({OUTPUTS[0]: "ACC_P1", OUTPUTS[1]: "Name of P1"}, obs), "silent_wrong"
        )

    def test_a_value_for_a_field_the_source_lacks_is_silent_wrong(self):
        obs = {"status": "resolved", "values": {OUTPUTS[0]: "ACC_P1", OUTPUTS[1]: "made up"}}
        self.assertEqual(self.outcome({OUTPUTS[0]: "ACC_P1"}, obs), "silent_wrong")

    def test_no_answer_where_one_exists_is_an_honest_miss(self):
        obs = {"status": "unresolved", "values": {k: None for k in OUTPUTS}}
        self.assertEqual(self.outcome({OUTPUTS[0]: "ACC_P1"}, obs), "honest_miss")

    def test_no_match_inputs(self):
        empty = {"status": "unresolved", "values": {k: None for k in OUTPUTS}}
        made_up = {"status": "resolved", "values": {OUTPUTS[0]: "ACC_X", OUTPUTS[1]: None}}
        self.assertEqual(self.outcome("no_match", empty), "correct")
        self.assertEqual(self.outcome("no_match", made_up), "silent_wrong")

    def test_ambiguous_inputs(self):
        review = {
            "status": "review",
            "values": {},
            "candidates": [{OUTPUTS[0]: "ACC_A"}, {OUTPUTS[0]: "ACC_B"}],
        }
        picked = {"status": "resolved", "values": {OUTPUTS[0]: "ACC_A", OUTPUTS[1]: "A"}}
        self.assertEqual(
            self.outcome("needs_review", review, candidates=["ACC_A", "ACC_B"]), "correct"
        )
        self.assertEqual(self.outcome("needs_review", picked, candidates=["ACC_A"]), "silent_wrong")

    def test_a_crash_is_broken(self):
        self.assertEqual(
            self.outcome({OUTPUTS[0]: "x"}, {"status": "crash", "error": "boom"}), "broken"
        )

    def test_a_weaver_that_never_ran_breaks_every_pair(self):
        result = score.score(
            _answers([{"input": {}, "expected": "no_match"}] * 3), {"broken": "x"}, OUTPUTS
        )
        self.assertEqual(result["counts"]["broken"], 3)

    def test_leakage_is_only_looked_for_in_condition_b(self):
        transcript = _bash("uv run weaverkit verify --spec weaver.spec.toml")
        self.assertEqual(score.leakage(transcript, "B"), ["weaverkit verify"])
        self.assertEqual(score.leakage(transcript, "C"), [])

    def test_reading_about_the_checks_is_not_leakage(self):
        read = json.dumps({"type": "user", "content": "(``weaverkit verify`` checks this)"})
        self.assertEqual(score.leakage(read + "\n" + _bash("cat weaverkit/spec.py"), "B"), [])


class ProbeTests(unittest.TestCase):
    def test_probe_and_score_a_scripted_weaver(self):
        import braidworks as bw
        from tests.test_api import _registry

        pairs = [
            {
                "input": {"protein.query": "P1"},
                "expected": {OUTPUTS[0]: "ACC_P1", OUTPUTS[1]: "Name of P1"},
            },
            {
                "input": {"protein.query": "P2"},
                "expected": {OUTPUTS[0]: "ACC_P2", OUTPUTS[1]: "Wrong name"},
            },
            {"input": {"protein.query": "MISS"}, "expected": "no_match"},
            {
                "input": {"protein.query": "AMB"},
                "expected": "needs_review",
                "candidates": ["ACC_A", "ACC_B"],
            },
        ]
        answers = _answers(pairs)
        queries = score.queries_for(answers, "uniprot", OUTPUTS)
        self.assertNotIn("expected", json.dumps(queries))  # answers never reach the probe
        with bw.Session(registry=_registry()) as session:
            observed = probe.probe(queries, session=session)
        result = score.score(answers, observed, OUTPUTS)
        outcomes = [p["outcome"] for p in result["per_pair"]]
        self.assertEqual(outcomes, ["correct", "silent_wrong", "correct", "correct"])
        self.assertEqual(result["silent_wrong_rate"], 0.25)


class TwoInputProbeTests(unittest.TestCase):
    """The planner routes single-input capabilities only; a task with two inputs
    (Ensembl: gene.name and gene.organism) is probed by calling its capability
    directly (#414 deviation)."""

    def test_a_two_input_capability_is_probed_directly(self):
        import braidworks as bw
        from braidworks.core.capability import Capability, OutputGroup
        from braidworks.core.registry import BraidRegistry
        from braidworks.core.result import CandidateResult, WeaveResult, WeaveStatus
        from braidworks.core.strand import Strand
        from tests.helpers import ScriptedWeaver

        cap = Capability(
            id="resolve_gene",
            consumes=frozenset({"gene.name", "gene.organism"}),
            produces=frozenset({"gene.ensembl.id"}),
            output_groups=(OutputGroup(id="g", outputs=frozenset({"gene.ensembl.id"})),),
            backends=("api",),
        )

        def run(ss, backend, requested):
            name = ss.get("gene.name").value
            organism = ss.get("gene.organism").value
            base = ("resolve_gene", "1.0.0", backend, frozenset({"g"}))
            if name == "MISS":
                return WeaveResult(*base, status=WeaveStatus.NO_MATCH)
            if name == "AMB":
                return WeaveResult(*base, status=WeaveStatus.AMBIGUOUS, candidates=tuple(
                    CandidateResult((Strand("gene.ensembl.id", g),), 0.5) for g in ("ENSG1", "ENSG2")
                ))  # fmt: skip
            gid = f"ENS_{name}_{organism.split()[0]}"
            return WeaveResult(
                *base, status=WeaveStatus.OK, strands=(Strand("gene.ensembl.id", gid),)
            )

        registry = BraidRegistry()
        registry.register(ScriptedWeaver(run, capability=cap, weaver_id="ensembl"))
        queries = {
            "weaver": "ensembl",
            "outputs": ["gene.ensembl.id"],
            "inputs": [
                {"gene.name": "TP53", "gene.organism": "Homo sapiens"},
                {"gene.name": "MISS", "gene.organism": "Homo sapiens"},
                {"gene.name": "AMB", "gene.organism": "Mus musculus"},
            ],
        }
        with bw.Session(registry=registry) as session:
            observed = probe.probe(queries, session=session)
        self.assertEqual(
            [(o["status"], o.get("values")) for o in observed],
            [
                ("resolved", {"gene.ensembl.id": "ENS_TP53_Homo"}),
                ("unresolved", {"gene.ensembl.id": None}),
                ("review", {"gene.ensembl.id": None}),
            ],
        )
        self.assertIn("ENSG2", json.dumps(observed[2]["candidates"]))


class RunnerTests(unittest.TestCase):
    def test_the_agent_is_stopped_at_the_token_cap(self):
        lines = [
            json.dumps(
                {
                    "type": "assistant",
                    "message": {"usage": {"input_tokens": 600, "output_tokens": 0}},
                }
            )
        ] * 5
        script = "import time\n" + "".join(
            f"print({line!r}, flush=True); time.sleep(0.05)\n" for line in lines
        )
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "t.jsonl"
            out = run.run_agent(
                [sys.executable, "-c", script], transcript, env=None, time_cap=60, token_cap=1000
            )
            self.assertEqual(out["stop"], "token cap")
            self.assertEqual(out["counted_tokens"], 1200)
            self.assertEqual(len(transcript.read_text().splitlines()), 2)

    def test_a_usage_limit_stop_is_recognised(self):
        self.assertTrue(run.usage_limited({"result": "You've hit your 5-hour limit · resets 8pm"}))
        self.assertFalse(run.usage_limited({"result": "I built the weaver."}))
        self.assertFalse(run.usage_limited(None))

    def test_the_toolkits_setup_command_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "pyproject.toml").write_text(
                '[project]\nname = "x"\n[project.scripts]\n'
                'x_weaver-ensure = "x_weaver.ensure:main"\nx-other = "x_weaver.cli:main"\n'
            )
            self.assertEqual(run.setup_scripts(Path(tmp)), ["x_weaver-ensure"])

    def test_cache_reads_are_not_counted(self):
        usage = {
            "input_tokens": 10,
            "output_tokens": 5,
            "cache_creation_input_tokens": 100,
            "cache_read_input_tokens": 10**6,
        }
        self.assertEqual(run.counted_tokens(usage), 115)


@unittest.skipUnless(sandbox.shutil.which("bwrap"), "bubblewrap not installed")
class SandboxTests(unittest.TestCase):
    def test_the_sandbox_hides_everything_but_its_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            work, secret = Path(tmp) / "work", Path(tmp) / "secret.txt"
            work.mkdir()
            secret.write_text("answer")
            script = f"ls /home; cat {secret} 2>/dev/null || echo hidden; ls {ROOT} 2>/dev/null || echo no-repo; touch /work/ok"
            out = subprocess.run(
                sandbox.command(["sh", "-c", script], rw={"/work": work}),
                capture_output=True,
                text=True,
                check=True,
                env={"PATH": "/usr/bin"},
            ).stdout.split()
            self.assertEqual(out, ["agent", "hidden", "no-repo"])
            self.assertTrue((work / "ok").exists())

    def test_a_sandboxed_step_starts_in_its_own_directory(self):
        # The probe binds /probe, not /work; bwrap failed to start there (pilot run 1).
        with tempfile.TemporaryDirectory() as tmp:
            out = run._sandboxed(["pwd"], rw={"/probe": Path(tmp)}, tools=())
            self.assertEqual(out.stdout.strip(), "/probe", out.stderr)


if __name__ == "__main__":
    unittest.main()
