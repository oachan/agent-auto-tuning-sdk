import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

from agent_auto_tuning import demo_agent
from agent_auto_tuning.experiment import run_experiment


class ExperimentTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        (self.source / "knowledge").mkdir(parents=True)
        self.knowledge = self.source / "knowledge/support.json"
        self.knowledge.write_text('{"hours": "09:00–18:00", "cases": 0}', encoding="utf-8")
        (self.source / "harness.json").write_text(
            '{"version": "base", "opening": "Hello."}', encoding="utf-8",
        )
        self.candidate = self.root / "candidate.json"
        self.candidate.write_text(
            '{"version": "candidate", "opening": "Welcome."}', encoding="utf-8",
        )
        self.command = [sys.executable, str(Path(demo_agent.__file__).resolve())]

    def run_case(self, *, command=None, **task_fields):
        experiment = run_experiment(
            self.command if command is None else command,
            {"ticket": "test-1", **task_fields},
            self.source, self.candidate, self.root / "output",
        )
        return experiment, json.loads((experiment / "report.json").read_text())

    def test_same_command_loads_distinct_harnesses_in_isolated_workspaces(self):
        original = {
            path.relative_to(self.source): path.read_bytes()
            for path in self.source.rglob("*") if path.is_file()
        }
        experiment, report = self.run_case()
        self.assertTrue(report["source_preserved"])
        self.assertEqual(report["command"], self.command)
        self.assertEqual(json.loads((experiment / report["task"]).read_text()), {"ticket": "test-1"})

        for name, version, greeting in [
            ("baseline", "base", "Hello."),
            ("candidate", "candidate", "Welcome."),
        ]:
            root = experiment / name
            run = report["runs"][name]
            self.assertEqual(run["status"], "succeeded")
            self.assertEqual(run["returncode"], 0)
            self.assertEqual(run["harness_verification"], "confirmed")
            stdout = json.loads((root / run["stdout"]).read_text())
            self.assertEqual(stdout, {
                "ticket": "test-1", "answer": f"{greeting} 09:00–18:00", "prior_cases": 0,
            })
            trace_event = json.loads((root / run["trace"]).read_text().splitlines()[0])
            self.assertEqual(run["harness_evidence"], trace_event)
            self.assertEqual(trace_event["run_id"], run["run_id"])
            self.assertEqual(trace_event["step_id"], "load-harness")
            self.assertEqual(trace_event["version"], version)
            initial = (root / run["initial_snapshot"] / "harness.json").read_bytes()
            self.assertEqual(trace_event["sha256"], hashlib.sha256(initial).hexdigest())
            self.assertEqual(
                (root / run["initial_knowledge"] / "support.json").read_bytes(),
                original[Path("knowledge/support.json")],
            )
            working_knowledge = root / run["workspace"] / "knowledge/support.json"
            self.assertEqual(json.loads(working_knowledge.read_text())["cases"], 1)

        self.assertNotEqual(report["runs"]["baseline"]["run_id"], report["runs"]["candidate"]["run_id"])
        self.assertEqual(original, {
            path.relative_to(self.source): path.read_bytes()
            for path in self.source.rglob("*") if path.is_file()
        })
        diff = (experiment / report["diff"]).read_text()
        self.assertIn('-{"version": "base", "opening": "Hello."}', diff)
        self.assertIn('+{"version": "candidate", "opening": "Welcome."}', diff)

        rerun, rerun_report = self.run_case()
        self.assertNotEqual(experiment, rerun)
        self.assertNotEqual(report["runs"]["baseline"]["run_id"], rerun_report["runs"]["baseline"]["run_id"])
        self.assertEqual((rerun / "candidate.diff").read_text(), diff)
        self.assertTrue((experiment / "report.json").is_file())

    def test_missing_evidence_keeps_execution_status_and_trace(self):
        experiment, report = self.run_case(simulate="missing_evidence")
        for name, run in report["runs"].items():
            self.assertEqual(run["status"], "succeeded")
            self.assertEqual(run["harness_verification"], "unconfirmed")
            self.assertIsNone(run["harness_evidence"])
            self.assertTrue((experiment / name / run["trace"]).is_file())

    def test_command_failure_keeps_exit_code_and_stderr(self):
        experiment, report = self.run_case(simulate="failure")
        for name, run in report["runs"].items():
            self.assertEqual(run["status"], "failed")
            self.assertEqual(run["returncode"], 7)
            self.assertEqual(run["harness_verification"], "unconfirmed")
            self.assertIsNone(run["trace"])
            self.assertIn("Support service unavailable", (experiment / name / run["stderr"]).read_text())

    def test_unavailable_executable_is_a_launch_error(self):
        experiment, report = self.run_case(command=[str(self.root / "missing-agent")])
        for name, run in report["runs"].items():
            self.assertEqual(run["status"], "launch_error")
            self.assertIsNone(run["returncode"])
            self.assertIn("missing-agent", (experiment / name / run["stderr"]).read_text())

    def test_report_detects_agent_loading_baseline_for_candidate(self):
        fixed_harness = self.root / "global-harness.json"
        fixed_harness.write_bytes((self.source / "harness.json").read_bytes())
        agent = self.root / "fixed_agent.py"
        script = Path(demo_agent.__file__).read_text()
        agent.write_text(script.replace('Path("harness.json")', f"Path({str(fixed_harness)!r})"))
        _, report = self.run_case(command=[sys.executable, str(agent)])

        baseline, candidate = (report["runs"][name] for name in ("baseline", "candidate"))
        self.assertEqual(baseline["harness_verification"], "confirmed")
        self.assertEqual(candidate["status"], "succeeded")
        self.assertEqual(candidate["harness_verification"], "mismatch")
        self.assertEqual(candidate["harness_evidence"]["version"], "base")
        self.assertEqual(candidate["expected_harness"]["version"], "candidate")

    def test_rejects_workspace_symlink(self):
        (self.source / "shared.json").symlink_to(self.candidate)
        with self.assertRaisesRegex(ValueError, "regular file or directory"):
            self.run_case()
