"""Check paired scoring and error classification with known outcomes."""

import sys
import tempfile
import unittest
from pathlib import Path

from agent_auto_tuning.runtime.commands import load_json, write_json
from agent_auto_tuning.review.evaluation import evaluate


class EvaluationTest(unittest.TestCase):
    def test_reports_improvements_regressions_and_separate_errors(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "initial"
            project.mkdir()
            (root / "native").mkdir()
            (project / "SKILL.md").write_text("base")
            (root / "candidate.md").write_text("new")
            command = root / "command.py"
            command.write_text(
                """import hashlib, json, os, sys
from pathlib import Path
data = json.load(sys.stdin)
task = data.get("task", data)
case = task["id"]
if sys.argv[1] == "agent":
    assert "reference" not in task
    harness = Path(task["harness_file"]).read_bytes()
    new = harness == b"new"
    if case == "execution-failed" and new:
        sys.exit(7)
    Path(os.environ["AGENT_TUNE_TRACE_PATH"]).write_text(json.dumps({
        "event": "harness_loaded", "run_id": os.environ["AGENT_TUNE_RUN_ID"],
        "step_id": "load", "sha256": hashlib.sha256(harness).hexdigest(),
    }) + "\\n")
    value = new if case == "improved" else not new if case == "regressed" else False
    print(json.dumps({"value": int(value), "usage": {"cost_usd": 0.02 if new else 0.01}}))
else:
    assert data["reference"] == 1
    assert data["execution"]["run_id"]
    if case == "evaluation-failed":
        sys.exit(9)
    value = json.loads(data["output"])["value"]
    step_id = "missing" if case == "invalid-evidence" else "load"
    print(json.dumps({
        "score": value, "success": bool(value), "evidence_refs": [
            {"run_id": data["execution"]["run_id"], "step_id": step_id}
        ],
    }))
""",
            )
            cases = ["improved", "regressed", "wrong", "execution-failed", "evaluation-failed",
                     "invalid-evidence"]
            tasks = [{"id": case, "instruction": "Evaluate a known fixture outcome."} for case in cases]
            write_json(root / "tasks.json", {"holdout": tasks})
            write_json(root / "evaluation-references.json", {case: 1 for case in cases})
            report = {
                "run_id": "run-test", "initial_project": "initial", "native": "native",
                "settings": {
                    "agent_command": [sys.executable, str(command), "agent"],
                    "evaluation_command": [sys.executable, str(command), "score"],
                    "evaluation_version": "fixture-v1",
                    "timeout": 15,
                },
            }
            candidate = {"id": "candidate", "target": "SKILL.md", "source": "candidate.md"}
            result = load_json(evaluate(root, report, candidate))
            by_id = {row["task_id"]: row for row in result["cases"]}
            self.assertEqual([by_id[case]["comparison"] for case in cases],
                             ["improved", "regressed", "unchanged", "unresolved", "unresolved", "unresolved"])
            self.assertEqual(by_id["wrong"]["candidate"]["status"], "wrong_answer")
            self.assertEqual(by_id["execution-failed"]["candidate"]["status"], "execution_error")
            self.assertEqual(by_id["evaluation-failed"]["candidate"]["status"], "evaluation_error")
            self.assertEqual(by_id["execution-failed"]["candidate"]["run"]["returncode"], 7)
            self.assertEqual(by_id["evaluation-failed"]["candidate"]["evaluation"]["returncode"], 9)
            invalid = by_id["invalid-evidence"]["candidate"]
            self.assertEqual(invalid["status"], "evaluation_error")
            self.assertIsNone(invalid["score"])
            self.assertIn("one step", invalid["error"])
            valid = by_id["improved"]["candidate"]
            self.assertEqual(valid["evidence_refs"], [{"run_id": valid["run"]["run_id"], "step_id": "load"}])
            self.assertTrue(result["benchmark_revision"])
            self.assertEqual(result["evaluator"]["version"], "fixture-v1")
            self.assertEqual(result["summary"]["baseline"]["agent_usd_per_case"], 0.01)
            self.assertIsNone(result["summary"]["candidate"]["agent_usd_per_case"])
            self.assertEqual(result["summary"]["candidate"]["reported_cost_cases"], 5)
            self.assertIsNone(result["optimization"]["total_usd"])
