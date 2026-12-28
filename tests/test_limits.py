"""Check spending, environment and read limits with local commands only."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from agent_auto_tuning.review.evaluation import evaluate
from agent_auto_tuning.runtime.commands import invoke, load_json, loaded_files, sha256, write_json
from agent_auto_tuning.runtime.limits import SANDBOX, BudgetExceeded, Limits, validate_limits

PAID = 'import json; print(json.dumps({"usage": {"cost_usd": 0.4}}))'


def sandbox_works():
    try:
        return subprocess.run([SANDBOX, "-p", "(version 1)(allow default)", "/usr/bin/true"],
                              capture_output=True, check=False).returncode == 0
    except OSError:
        return False


class LimitsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.count = 0

    def settings(self, **overrides):
        return {"project": str(self.root / "project"), "tasks": str(self.root / "tasks.json"),
                "output_dir": str(self.root / "runs"), "agent_command": ["agent"], **overrides}

    def budget(self, maximum, estimate=0.5, **overrides):
        return {"max_usd": maximum, "estimates_usd": {"agent_command": estimate}, **overrides}

    def call(self, limits, code, timeout=20, args=()):
        self.count += 1
        workspace = self.root / "runs" / f"workspace-{self.count}"
        workspace.mkdir(parents=True)
        return invoke([sys.executable, "-c", code, *args], {}, workspace,
                      self.root / "runs" / f"artifacts-{self.count}",
                      name="agent_command", limits=limits, timeout=timeout)

    def test_cap_stops_before_the_call_that_could_pass_it(self):
        limits = Limits(self.settings(budget=self.budget(1.0)), self.root / "runs")
        self.call(limits, PAID)
        self.call(limits, PAID)  # 0.4 used + 0.5 estimated fits in 1.0.
        with self.assertRaisesRegex(BudgetExceeded, "Budget stop before agent_command"):
            self.call(limits, PAID)
        summary = limits.summary()
        self.assertAlmostEqual(summary["used_usd"], 0.8)
        self.assertEqual(summary["calls"], 2)
        self.assertFalse((self.root / "runs/artifacts-3").exists())

    def test_parallel_calls_cannot_share_the_same_remaining_budget(self):
        limits = Limits(self.settings(budget=self.budget(1.0)), self.root / "runs")

        def reserve(_):
            try:
                return limits.reserve("agent_command")
            except BudgetExceeded:
                return None
        with ThreadPoolExecutor(8) as pool:
            granted = [call for call in pool.map(reserve, range(8)) if call]
        self.assertEqual(len(granted), 2)

    def test_runs_share_one_ledger_and_keep_interrupted_reservations(self):
        budget = self.budget(1.0, ledger=str(self.root / "round.jsonl"))
        first = Limits(self.settings(budget=budget), self.root / "runs/one")
        first.reserve("agent_command")  # Never settled, as after a crash.
        second = Limits(self.settings(budget=budget), self.root / "runs/two")
        second.settle(second.reserve("agent_command"), 0.5, True)
        self.assertEqual(second.summary()["unknown_cost_calls"], 1)
        with self.assertRaises(BudgetExceeded):
            second.reserve("agent_command")

    def test_unknown_cost_stops_the_run_unless_the_command_is_declared_free(self):
        limits = Limits(self.settings(budget=self.budget(5.0)), self.root / "runs")
        with self.assertRaisesRegex(BudgetExceeded, "without reporting"):
            self.call(limits, "print('{}')")
        with self.assertRaises(BudgetExceeded):
            self.call(limits, PAID)
        free = Limits(self.settings(budget=self.budget(0, 0)), self.root / "free")
        self.assertEqual(self.call(free, "print('{}')")["status"], "succeeded")

    def test_timeout_keeps_the_estimate_and_stops_child_processes(self):
        limits = Limits(self.settings(budget=self.budget(5.0)), self.root / "runs")
        marker = self.root / "child-survived"
        child = f"import time, pathlib; time.sleep(3); pathlib.Path({str(marker)!r}).touch()"
        code = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(30)"
        self.assertEqual(self.call(limits, code, timeout=1)["status"], "timeout")
        self.assertEqual(limits.summary()["used_usd"], 0.5)
        time.sleep(3)
        self.assertFalse(marker.exists())

    def test_only_listed_environment_variables_reach_commands(self):
        code = "import json, os; print(json.dumps(dict(os.environ)))"
        with mock.patch.dict(os.environ, {"TUNE_SECRET": "s", "TUNE_KEY": "k"}):
            record = self.call(Limits(self.settings(env=["TUNE_KEY"]), self.root / "runs"), code)
        seen = load_json(record["stdout"])
        self.assertEqual(seen["TUNE_KEY"], "k")
        self.assertNotIn("TUNE_SECRET", seen)
        self.assertIn("AGENT_TUNE_TRACE_PATH", seen)
        self.assertNotIn('"k"', Path(record["stdout"]).with_name("execution.json").read_text())

    def test_invalid_limits_are_rejected(self):
        (self.root / "runs").mkdir()
        (self.root / "tasks.json").write_text("{}")
        for overrides in (
            {"budget": {"max_usd": -1, "estimates_usd": {}}},
            {"budget": {"max_usd": True, "estimates_usd": {}}},
            {"budget": {"max_usd": 1, "estimates_usd": {}}},
            {"budget": {"max_usd": 1, "estimates_usd": {"agent_command": 1, "typo": 1}}},
            {"env": ["TUNE_VARIABLE_THAT_IS_NOT_SET"]},
            {"readable_paths": ["tasks.json"]},
            {"readable_paths": ["."]},
        ):
            with self.subTest(overrides), self.assertRaises(ValueError):
                validate_limits(self.settings(**overrides), self.root)

    @unittest.skipUnless(sandbox_works(), "macOS sandbox-exec cannot run here")
    def test_agent_reads_only_its_workspace_and_listed_paths(self):
        (self.root / "project").mkdir()
        (self.root / "data").mkdir()
        (self.root / "data/table.txt").write_text("listed")
        (self.root / "private.json").write_text("answer")
        (self.root / "tasks.json").write_text("holdout")
        limits = Limits(self.settings(readable_paths=[str(self.root / "data")],
                                      evaluation_references=str(self.root / "private.json")), self.root / "runs")
        code = """import json, os, sys
from pathlib import Path
result = {}
for path in sys.argv[1:]:
    try:
        result[path] = Path(path).read_text()
    except PermissionError:
        result[path] = None
try:
    Path(sys.argv[2]).write_text("changed")
    result["write"] = True
except PermissionError:
    result["write"] = False
Path("note.txt").write_text("ok")
Path(os.environ["AGENT_TUNE_TRACE_PATH"]).write_text("{}")
print(json.dumps(result))
"""
        paths = [str(self.root / name) for name in ("data/table.txt", "tasks.json")]
        hidden = self.root / "elsewhere.txt"
        hidden.write_text("unlisted")
        # argv files are readable, so pass the unlisted paths without revealing them as arguments.
        wrapped = code.replace("sys.argv[1:]", "ARGS").replace("sys.argv[2]", "ARGS[1]")
        wrapped = f"ARGS = {[*paths, str(self.root / 'private.json'), str(hidden)]!r}\n" + wrapped
        record = self.call(limits, wrapped)
        self.assertEqual(record["status"], "succeeded", Path(record["stderr"]).read_text())
        self.assertEqual(record["read_access"], "limited")
        self.assertIsNotNone(record["trace"])
        seen = load_json(record["stdout"])
        self.assertEqual(seen.pop("write"), False)
        self.assertEqual(list(seen.values()), ["listed", None, None, None])

    def test_changed_files_need_matching_load_evidence(self):
        harness = self.root / "harness"
        (harness / "skills/a").mkdir(parents=True)
        (harness / "systemprompt.md").write_text("one")
        (harness / "skills/a/SKILL.md").write_text("two")
        paths = ["systemprompt.md", "skills/a/SKILL.md"]
        trace = self.root / "trace.jsonl"

        def status(*events):
            trace.write_text("".join(json.dumps(
                {"run_id": "r", "step_id": str(index), **event}) + "\n" for index, event in enumerate(events)))
            return list(loaded_files({"run_id": "r", "trace": str(trace)}, harness, paths).values())
        main = {"event": "harness_loaded", "sha256": sha256(harness / "systemprompt.md")}
        skill = {"event": "harness_file_loaded", "path": paths[1], "sha256": sha256(harness / paths[1])}
        self.assertEqual(status(main), ["confirmed", "unconfirmed"])
        self.assertEqual(status(main, skill), ["confirmed", "confirmed"])
        self.assertEqual(status(main, {**skill, "sha256": "old"}), ["confirmed", "mismatch"])

    def test_evaluation_keeps_finished_cases_when_the_budget_runs_out(self):
        root = self.root / "run"
        (root / "native").mkdir(parents=True)
        (root / "initial").mkdir()
        (root / "initial/SKILL.md").write_text("base")
        (root / "candidate.md").write_text("new")
        code = """import hashlib, json, os, sys
from pathlib import Path
task = json.load(sys.stdin)
Path(os.environ["AGENT_TUNE_TRACE_PATH"]).write_text(json.dumps({
    "event": "harness_loaded", "run_id": os.environ["AGENT_TUNE_RUN_ID"], "step_id": "load",
    "sha256": hashlib.sha256(Path(task["harness_file"]).read_bytes()).hexdigest()}))
print(json.dumps({"value": 1, "usage": {"cost_usd": 0.4}}))
"""
        tasks = [{"id": name, "instruction": "Answer."} for name in ("one", "two")]
        write_json(root / "tasks.json", {"holdout": tasks})
        write_json(root / "evaluation-references.json", {"one": {"value": 1}, "two": {"value": 1}})
        settings = {"agent_command": [sys.executable, "-c", code], "timeout": 20, "budget": self.budget(1.4)}
        report = {"run_id": "run", "initial_project": "initial", "native": "native", "settings": settings}
        result = load_json(evaluate(root, report, {"id": "c", "target": "SKILL.md", "source": "candidate.md"}))
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual([case["task_id"] for case in result["cases"]], ["one"])
        self.assertEqual(result["planned_cases"], 2)
        self.assertIn("Budget stop", result["stop_reason"])


if __name__ == "__main__":
    unittest.main()
