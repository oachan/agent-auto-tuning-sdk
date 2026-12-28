"""Check candidate selection and the adoption gate with scripted commands."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_auto_tuning.review.acceptance import (
    _p_value,
    validate_acceptance,
    validate_acceptance_tasks,
)
from agent_auto_tuning.review.adoption import apply
from agent_auto_tuning.review.artifacts import fingerprint
from agent_auto_tuning.review.evaluation import evaluate
from agent_auto_tuning.review.selection import check_training, select_candidate
from agent_auto_tuning.runtime.commands import load_json, write_json
from agent_auto_tuning.runtime.limits import Limits

# A Skill lists the tasks it solves. "bad:x" adds one error on x, "crash:x" stops the Agent on x,
# "mute:x" gives no verdict on x and "silent" reports no cost.
COMMAND = '''import hashlib, json, os, sys
from pathlib import Path
data = json.load(sys.stdin)
if sys.argv[1] == "agent":
    raw = Path(data["harness_file"]).read_bytes()
    words = raw.decode().split()
    if "crash:" + data["id"] in words:
        sys.exit(3)
    Path(os.environ["AGENT_TUNE_TRACE_PATH"]).write_text(json.dumps({
        "event": "harness_loaded", "run_id": os.environ["AGENT_TUNE_RUN_ID"], "step_id": "load",
        "sha256": hashlib.sha256(raw).hexdigest()}))
    cost = 0.02 if "costly" in words else 0.01
    print(json.dumps({"ok": data["id"] in words, "wrong": int("bad:" + data["id"] in words),
                      "mute": "mute:" + data["id"] in words, "usage": {"cost_usd": cost}}))
else:
    output = json.loads(data["output"])
    print(json.dumps({"score": float(output["ok"]), "success": None if output["mute"] else output["ok"],
                      "quality": {"wrong": output["wrong"], "kept": not output["wrong"]}}))
'''
HOLDOUT = [f"h{index}" for index in range(1, 9)]
ALL = " ".join(HOLDOUT)


class AcceptanceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.count = 0

    def experiment(self, candidates, original="h1", validation=None, manual=None, **holdout):
        """Build a finished run whose native engine proposed the given Skill texts."""
        self.count += 1
        root = self.base / f"case-{self.count}/runs/run"
        (root / "native").mkdir(parents=True)
        (root / "initial").mkdir()
        (root / "initial/SKILL.md").write_text(original)
        listed = []
        for index, text in enumerate(candidates, 1):
            (root / f"native/{index}.md").write_text(text)
            listed.append({"id": f"round:{index}", "target": "SKILL.md", "source": f"native/{index}.md"})
        for name in ("review.artifacts", "review.selection"):
            patch = mock.patch(f"agent_auto_tuning.{name}.native_artifacts", return_value=(listed, []))
            patch.start()
            self.addCleanup(patch.stop)
        script = self.base / "command.py"
        script.write_text(COMMAND)
        write_json(root / "tasks.json", {
            "validation": [{"id": name, "instruction": "Answer."} for name in ("v1", "v2", "v3")],
            "holdout": [{"id": name, "instruction": "Answer."} for name in HOLDOUT],
        })
        settings = {
            "project": str(self.base / "project"), "output_dir": str(root.parent), "timeout": 20,
            "agent_command": [sys.executable, str(script), "agent"],
            "evaluation_command": [sys.executable, str(script), "score"],
            "budget": {"max_usd": 5, "estimates_usd": {"agent_command": 0.01, "evaluation_command": 0}},
            "acceptance": {
                "validation": validation or {}, "must_not_worsen": ["quality.wrong", "quality.kept"],
                "holdout": {"min_additional_correct": 2, "repeats": 1, **holdout},
            },
        }
        report = {"run_id": root.name, "status": "complete", "source_preserved": True, "native": "native",
                  "initial_project": "initial", "settings": settings}
        if manual is not None:
            rule = self.base / f"manual-{self.count}.md"
            rule.write_text(manual)
            settings["acceptance"]["holdout"]["manual_rule"] = str(rule)
            (root / "manual-rule").mkdir()
            (root / "manual-rule/SKILL.md").write_text(manual)
            report["manual_rule_fingerprint"] = fingerprint(root / "manual-rule/SKILL.md")
        validate_acceptance(settings, self.base)
        report["candidate_fingerprints"] = {row["id"]: fingerprint(root / row["source"]) for row in listed}
        report["selection"] = select_candidate(root, report, Limits(settings, root))
        return root, report, listed

    def accept(self, *args, **kwargs):
        root, report, listed = self.experiment(*args, **kwargs)
        self.assertEqual(report["selection"]["status"], "selected", report["selection"])
        candidate = next(row for row in listed if row["id"] == report["selection"]["candidate_id"])
        return root, report, candidate, load_json(evaluate(root, report, candidate))

    def target(self, original="h1"):
        target = Path(tempfile.mkdtemp(prefix="target-", dir=self.base))
        (target / "SKILL.md").write_text(original)
        return target

    def assert_blocked(self, root, report, candidate, message):
        target = self.target()
        with self.assertRaisesRegex(ValueError, message):
            apply(root, report, candidate, target)
        self.assertEqual((target / "SKILL.md").read_text(), "h1")

    def states(self, result):
        return {row["name"]: row["status"] for row in result["acceptance"]["checks"]}

    def test_tuning_starts_only_after_a_confirmed_wrong_answer(self):
        cases = {
            "all passed": ("t1 t2", "all_passed", [], []),
            "one wrong": ("t1", "failures_found", ["t2"], []),
            "wrong and crashed": ("crash:t1", "failures_found", ["t2"], ["execution_error"]),
            "crash is not a wrong answer": ("t1 crash:t2", "undetermined", [], ["execution_error"]),
            "no verdict is not a wrong answer": ("t1 mute:t2", "undetermined", [], ["no success verdict"]),
        }
        for name, (original, status, failed, reasons) in cases.items():
            with self.subTest(name):
                root, report, _ = self.experiment([], original=original)
                write_json(root / "tasks.json", {"train": [
                    {"id": task, "instruction": "Answer."} for task in ("t1", "t2")]})
                check = check_training(root, report, "SKILL.md", Limits(report["settings"], root))
                self.assertEqual((check["status"], check["failed_tasks"]), (status, failed))
                self.assertEqual([row["reason"] for row in check["unresolved"]], reasons)
                self.assertEqual((check["tasks"], check["runs"]), (2, 2))

    def test_a_broken_scorer_is_not_a_task_failure(self):
        root, report, _ = self.experiment([], original="t1")
        write_json(root / "tasks.json", {"train": [{"id": "t2", "instruction": "Answer."}]})
        report["settings"]["evaluation_command"] = [sys.executable, "-c", "raise SystemExit(1)"]
        check = check_training(root, report, "SKILL.md", Limits(report["settings"], root))
        self.assertEqual((check["status"], check["failed_tasks"]), ("undetermined", []))
        self.assertEqual(check["unresolved"][0]["reason"], "evaluation_error")

    def test_validation_freezes_the_best_candidate_and_tests_identical_ones_once(self):
        root, report, _ = self.experiment(["v1", "h1", "v1 v2", "v1", "v2 v1", "v1 v2 v3 bad:v3"])
        selection = report["selection"]
        self.assertEqual(selection["candidate_id"], "round:3")  # The first of two that solve two tasks.
        rows = {row["candidate_id"]: row for row in selection["candidates"]}
        self.assertEqual(rows["round:2"]["reason"], "same as the original")
        self.assertEqual(rows["round:4"]["status"], "duplicate")
        self.assertEqual(rows["round:6"]["status"], "failed")  # Most correct, but with a new error.
        self.assertEqual(len(list(root.glob("selection/1/*/*/agent"))), 3 * 5)
        self.assertFalse(list(root.glob("**/holdout-usage.jsonl")))

    def test_nothing_is_frozen_unless_validation_beats_the_original(self):
        cases = {
            "none": (["x"], {}, "none", 6),
            "only changes nothing": (["h1", "h1"], {}, "none", 0),
            "below the registered margin": (["v1"], {"min_additional_correct": 2}, "none", 6),
            "crashes": (["v1 v2 crash:v3"], {}, "undetermined", 6),
        }
        for name, (candidates, validation, status, runs) in cases.items():
            with self.subTest(name):
                root, report, listed = self.experiment(candidates, validation=validation)
                self.assertEqual(report["selection"]["status"], status)
                self.assertIsNone(report["selection"]["candidate_id"])
                self.assertEqual(len(list(root.glob("selection/1/*/*/agent"))), runs)
                with self.assertRaisesRegex(ValueError, "The original stays"):
                    evaluate(root, report, listed[0])
                self.assertFalse((root / "evaluations").exists())
                self.assert_blocked(root, report, listed[0], "The original stays")

    def test_passing_candidate_applies_once_and_only_unchanged(self):
        root, report, candidate, result = self.accept([f"v1 {ALL}", "v2"], protected_tasks=["h1"])
        self.assertEqual(result["acceptance"]["status"], "passed", result["acceptance"])
        self.assertEqual(result["holdout_usage"], {"earlier_uses": 0, "earlier_runs": 0})
        with self.assertRaisesRegex(ValueError, "final holdout result"):
            evaluate(root, report, candidate)
        other = {**candidate, "id": "round:2", "source": "native/2.md"}
        self.assert_blocked(root, report, other, "Validation froze round:1")
        target = self.target()
        receipt = load_json(apply(root, report, candidate, target))
        self.assertEqual(receipt["evaluation_id"], result["eval_id"])
        self.assertEqual((target / "SKILL.md").read_text(), f"v1 {ALL}")
        (root / candidate["source"]).write_text("edited later")
        self.assert_blocked(root, report, candidate, "changed after validation")

    def test_registered_rules_cannot_be_relaxed_afterwards(self):
        root, report, candidate, result = self.accept([f"v1 {ALL}"])
        self.assertEqual(result["acceptance"]["status"], "passed")
        report["settings"]["acceptance"]["holdout"]["min_additional_correct"] = 1
        self.assert_blocked(root, report, candidate, "registered rules")

    def test_failed_and_undetermined_results_block_adoption(self):
        cases = {
            "too few": ("v1 h1 h2", {}, "additional_correct", "failed"),
            "new error": (f"v1 {ALL} bad:h2", {}, "must_not_worsen", "failed"),
            "protected": ("v1 h2 h3 h4 h5", {"protected_tasks": ["h1"]}, "protected_tasks", "failed"),
            "p value": ("v1 h1 h2 h3 h4 h5", {"max_p_value": 0.05}, "p_value", "failed"),
            "cost": (f"v1 {ALL} costly", {"max_cost_ratio": 1.5}, "cost_per_task", "failed"),
            "crash": (f"v1 {ALL} crash:h8", {}, "paired_results", "undetermined"),
            "no verdict": (f"v1 {ALL} mute:h8", {}, "paired_results", "undetermined"),
        }
        for name, (text, rules, check, status) in cases.items():
            with self.subTest(name):
                root, report, candidate, result = self.accept([text], **rules)
                self.assertEqual(self.states(result)[check], status)
                self.assertEqual(result["acceptance"]["status"], status)
                self.assert_blocked(root, report, candidate, "failed" if status == "failed" else "undetermined")
        # An undetermined result may be measured again, and the repeat is on record.
        again = load_json(evaluate(root, report, candidate))
        self.assertEqual(again["holdout_usage"]["earlier_uses"], 1)
        rows = [json.loads(line) for line in (root.parent / "holdout-usage.jsonl").read_text().splitlines()]
        self.assertEqual([row["purpose"] for row in rows], ["acceptance", "acceptance"])

    def test_optional_limits_pass_when_met(self):
        _, _, _, result = self.accept([f"v1 {ALL}"], max_p_value=0.05, max_cost_ratio=1)
        self.assertEqual(result["acceptance"]["status"], "passed", result["acceptance"])
        self.assertAlmostEqual(_p_value(6, 0), 0.03125)
        self.assertEqual(_p_value(0, 0), 1)
        self.assertAlmostEqual(_p_value(8, 1), 0.0390625)

    def test_budget_stop_and_unknown_cost_are_undetermined(self):
        root, report, listed = self.experiment([f"v1 {ALL}"])
        report["settings"]["budget"]["max_usd"] = 0.1  # 0.06 was used by validation.
        result = load_json(evaluate(root, report, listed[0]))
        self.assertEqual((result["status"], result["acceptance"]["status"]), ("incomplete", "undetermined"))
        self.assert_blocked(root, report, listed[0], "undetermined")

        root, report, _candidate, result = self.accept([f"v1 {ALL} crash:h8"])
        self.assertEqual(self.states(result)["known_spending"], "undetermined")

    def test_changed_file_without_load_evidence_is_undetermined(self):
        root, report, listed = self.experiment([f"v1 {ALL}"])
        coverage = {"changed_files": {}, "status": "unconfirmed", "unconfirmed": ["guardrails.md"]}
        with mock.patch("agent_auto_tuning.review.evaluation._load_coverage", return_value=coverage):
            result = load_json(evaluate(root, report, listed[0]))
        self.assertEqual(self.states(result)["load_evidence"], "undetermined")
        self.assert_blocked(root, report, listed[0], "undetermined")

    def test_manual_rule_runs_last_and_must_not_win(self):
        cases = {
            "equal": ("v1 h1 h2 h3", "h4 h5 h6", "passed", True),
            "manual better": ("v1 h1 h2 h3", "h4 h5 h6 h7", "failed", True),
            "manual crashes": ("v1 h1 h2 h3", "h4 crash:h5", "undetermined", True),
            "not needed": ("v1 h1 h2", ALL, "failed", False),
        }
        for name, (text, manual, status, ran) in cases.items():
            with self.subTest(name):
                root, _report, _candidate, result = self.accept([text], manual=manual)
                self.assertEqual(result["acceptance"]["status"], status, result["acceptance"])
                self.assertEqual("manual_rule" in self.states(result), ran)
                self.assertEqual(len(list(root.glob("evaluations/*/1/*/manual_rule"))), 8 if ran else 0)

    def test_majority_decides_repeated_tasks(self):
        root, report, listed = self.experiment([f"v1 {ALL}"], repeats=3)
        with self.assertRaisesRegex(ValueError, "registered number of repeats is 3"):
            evaluate(root, report, listed[0], 1)
        result = load_json(evaluate(root, report, listed[0]))
        self.assertEqual(result["planned_cases"], 24)
        self.assertEqual(result["acceptance"]["counts"]["newly_correct"], 7)

    def test_run_without_rules_reports_but_never_applies(self):
        root, report, listed = self.experiment([f"v1 {ALL}"])
        del report["settings"]["acceptance"]
        result = load_json(evaluate(root, report, listed[0], 1))
        self.assertNotIn("acceptance", result)
        self.assert_blocked(root, report, listed[0], "No acceptance rules")

    def test_invalid_rules_are_rejected(self):
        project = self.base / "project"
        project.mkdir()
        (project / "rule.md").write_text("visible")
        good = {"min_additional_correct": 1, "repeats": 1}
        budget = {"max_usd": 1, "estimates_usd": {}}
        for rules in (
            {}, {"holdout": {}}, {"holdout": {"min_additional_correct": 1}},
            {"holdout": {**good, "repeats": 2}}, {"holdout": {**good, "min_additional_correct": 0}},
            {"holdout": {**good, "max_p_value": 0}}, {"holdout": {**good, "max_cost_ratio": True}},
            {"holdout": {**good, "typo": 1}}, {"holdout": good, "must_not_worsen": ["wrong"]},
            {"holdout": {**good, "manual_rule": "project/rule.md"}},
        ):
            with self.subTest(rules), self.assertRaises(ValueError):
                validate_acceptance({"project": str(project), "budget": budget, "acceptance": rules}, self.base)
        with self.assertRaisesRegex(ValueError, "budget"):
            validate_acceptance({"project": str(project), "acceptance": {"holdout": good}}, self.base)
        settings = {"project": str(project), "budget": budget, "acceptance": {"holdout": dict(good)}}
        validate_acceptance(settings, self.base)
        # Limits that were only proposed stay unset instead of getting a default.
        self.assertFalse({"max_p_value", "max_cost_ratio"} & set(settings["acceptance"]["holdout"]))
        one = [{"id": "a"}]
        for tasks in ({"validation": [], "holdout": one}, {"validation": one, "holdout": []}):
            with self.assertRaises(ValueError):
                validate_acceptance_tasks(settings, tasks)
        settings["acceptance"]["holdout"]["protected_tasks"] = ["b"]
        with self.assertRaisesRegex(ValueError, "not holdout tasks"):
            validate_acceptance_tasks(settings, {"validation": one, "holdout": one})


if __name__ == "__main__":
    unittest.main()
