"""End-to-end checks against the actual pinned upstream implementations."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_auto_tuning.runtime.commands import load_json, sha256, write_json
from agent_auto_tuning.history import load_history, task_digest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "agent_auto_tuning/ledger_example"
ENGINE_ENV = {
    "harness2": "AGENT_TUNE_TEST_HARNESS2",
    "wikiskill": "AGENT_TUNE_TEST_WIKISKILL",
}


class NativeWorkflowTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def cli(self, *args, succeeds=True):
        result = subprocess.run(
            [sys.executable, "-m", "agent_auto_tuning.cli", *map(str, args)],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode == 0, succeeds, result.stderr + result.stdout)
        return result

    def config(self, engine, variant="candidate", **overrides):
        command = [sys.executable, str(EXAMPLE / "command.py")]
        path = self.root / f"{engine}-{variant}.json"
        source = os.environ.get(ENGINE_ENV[engine])
        if not source and not overrides.get("history_only"):
            self.skipTest(f"Set {ENGINE_ENV[engine]} to the pinned checkout")
        write_json(path, {
            "project": str(EXAMPLE / "project"),
            "tasks": str(EXAMPLE / "tasks.json"),
            "output_dir": str(self.root / "runs"),
            "engine_source": source or str(self.root),
            "agent_command": [*command, "agent"],
            "editor_command": [*command, "editor", variant],
            "selection_command": [*command, "score"],
            "evaluation_command": [*command, "score"],
            **overrides,
        })
        return path

    def run_engine(self, engine, config):
        result = self.cli("run", "--engine", engine, "--config", config)
        root = Path(result.stdout.splitlines()[-1])
        report = load_json(root / "report.json")
        self.assertTrue(report["source_preserved"])
        self.assertTrue((root / "initial-project").is_dir())
        return root, report

    def compare(self, root, candidate, expected):
        path = self.cli("evaluate", "--run", root, "--candidate", candidate, "--repeats", 2)
        result = load_json(path.stdout.strip())
        self.assertEqual(result["paired_comparisons"], 4)
        self.assertEqual({row["task_id"] for row in result["cases"]}, {
            "ledger-holdout-1", "ledger-holdout-2",
        })
        self.assertEqual([row["comparison"] for row in result["cases"]], expected * 2)
        self.assertIsNone(result["optimization"]["total_usd"])
        self.assertEqual(result["summary"]["baseline"]["mean_score"], 0.5)
        for row in result["cases"]:
            for name in ("baseline", "candidate"):
                self.assertEqual(row[name]["load"]["status"], "confirmed")
                self.assertGreater(row[name]["run"]["seconds"], 0)
                self.assertIsNotNone(row[name]["behavior"])
        return result

    def test_failed_selector_identifies_command_and_artifacts(self):
        config = self.config("wikiskill", selection_command=[sys.executable, "-c", "raise SystemExit(9)"])
        result = self.cli("run", "--engine", "wikiskill", "--config", config, succeeds=False)
        status = json.loads(self.cli("status", "--run", result.stdout.strip()).stdout)
        self.assertEqual(status["status"], "failed")
        self.assertIn("selection_command", status["error"])
        self.assertIn("scorer", status["error"])
        self.assertIn("task and output only", result.stderr)

    def test_starter_runs_both_engines_with_builtin_evaluation(self):
        for engine, variable in ENGINE_ENV.items():
            with self.subTest(engine=engine):
                source = os.environ.get(variable)
                if not source:
                    self.skipTest(f"Set {variable} to the pinned checkout")
                directory = self.root / engine
                config = self.cli("init", "--directory", directory, "--engine-source", source).stdout.strip()
                check = json.loads(self.cli("check", "--engine", engine, "--config", config).stdout)
                self.assertEqual(check["task_counts"], {"train": 2, "validation": 1, "holdout": 2})
                self.assertFalse((directory / "runs").exists())
                root, report = self.run_engine(engine, config)
                self.assertEqual(report["status"], "complete")
                status = json.loads(self.cli("status", "--run", root).stdout)
                self.assertGreater(status["lesson_count"], 0)
                self.assertFalse(status["evaluations"])
                self.assertTrue((directory / "ledger" / "GUIDE.md").is_file())
                result = self.cli("evaluate", "--run", root, "--candidate", status["candidates"][-1], "--summary")
                self.assertIn("ledger-holdout-1 #1: improved", result.stderr)
                self.assertIn("Paired: 2/2", result.stderr)
                evaluation = load_json(result.stdout.strip())
                self.assertEqual(evaluation["evaluator"]["version"], "json-fields-v1")
                self.assertEqual([case["comparison"] for case in evaluation["cases"]], ["improved", "unchanged"])
                self.assertEqual(evaluation["cases"][0]["baseline"]["status"], "wrong_answer")
                self.assertEqual(evaluation["cases"][0]["candidate"]["status"], "scored")

    def test_harness2_probes_reviews_a_cited_lesson_and_applies(self):
        config = self.config("harness2")
        root, report = self.run_engine("harness2", config)
        self.assertEqual(report["status"], "complete")
        native = load_json(root / "native/native-summary.json")
        self.assertEqual(native["done"], 2)
        self.assertEqual(native["tasks"][1]["library_entries_before"]["seq"], 1)

        exported = json.loads(self.cli("lesson", "export", "--run", root).stdout)
        first = next(item for item in exported if item["id"] == "harness2:ledger-train-1:seq")
        self.assertEqual(first["usage"]["status"], "cited")
        self.assertTrue((root / first["usage"]["citations"][0]).is_file())
        self.assertGreaterEqual(len(first["evidence"]), 4)
        self.assertTrue(all((root / row["trace"]).is_file() for row in first["evidence"]))
        detail = json.loads(self.cli("lesson", "inspect", "--run", root, first["id"]).stdout)
        self.assertEqual(detail, first)
        self.assertTrue((root / detail["native_ref"]).is_file())

        candidate = "ledger-train-2:seq"
        diff = self.cli("diff", "--run", root, "--candidate", candidate).stdout
        self.assertIn("-Include only positive", diff)
        self.assertIn("+Include all signed", diff)
        self.compare(root, candidate, ["improved", "unchanged"])
        target = self.root / "target-h2"
        shutil.copytree(EXAMPLE / "project", target)
        applied = self.cli("apply", "--run", root, "--candidate", candidate, "--target", target)
        receipt = load_json(applied.stdout.strip())
        self.assertEqual(receipt["status"], "applied")
        self.assertIn("signed", (target / "harness/systemprompt.md").read_text())
        self.assertIn("positive", (Path(receipt["backup"]) / "systemprompt.md").read_text())
        self.assertIn("positive", (EXAMPLE / "project/harness/systemprompt.md").read_text())

    def test_wikiskill_accepts_and_rejects_distinct_candidates(self):
        root, report = self.run_engine("wikiskill", self.config("wikiskill"))
        self.assertEqual(report["status"], "complete")
        native = load_json(root / "native/native-report.json")
        self.assertEqual(native["rounds"][0]["verdict"], "ACCEPT")
        self.assertEqual(native["retained_score"], 1)
        exported = json.loads(self.cli("lesson", "export", "--run", root).stdout)
        self.assertEqual(exported[0]["usage"]["status"], "cited")
        self.assertEqual(exported[0]["candidates"], ["round:1"])
        self.assertTrue(all((root / row["trace"]).is_file() for row in exported[0]["evidence"]))
        self.compare(root, "round:1", ["improved", "unchanged"])

        target = self.root / "target-wiki"
        shutil.copytree(EXAMPLE / "project", target)
        (target / "SKILL.md").write_text("# User edit")
        self.cli("apply", "--run", root, "--target", target, succeeds=False)
        self.assertEqual((target / "SKILL.md").read_text(), "# User edit")
        shutil.copy2(EXAMPLE / "project/SKILL.md", target / "SKILL.md")
        receipt = load_json(self.cli("apply", "--run", root, "--target", target).stdout.strip())
        self.assertIn("signed", (target / "SKILL.md").read_text())
        self.assertIn("positive", Path(receipt["backup"]).read_text())

        rejected, _ = self.run_engine("wikiskill", self.config("wikiskill", "tie"))
        native = load_json(rejected / "native/native-report.json")
        decision = native["rounds"][0]
        self.assertEqual(decision["verdict"], "REJECT")
        self.assertNotEqual(decision["candidate_skill"]["sha256"], native["retained_skill"]["sha256"])
        self.assertIn("+Skip negative", self.cli("diff", "--run", rejected).stdout)
        self.assertEqual(native["retained_skill"]["sha256"], sha256(EXAMPLE / "project/SKILL.md"))

    def test_historical_trace_requires_one_provider_and_unambiguous_steps(self):
        tasks = load_json(EXAMPLE / "tasks.json")["train"]
        harness_hash = sha256(EXAMPLE / "project/SKILL.md")
        history = self.root / "history.jsonl"
        records = []
        for index, task in enumerate(tasks):
            run_id = f"run-{index}"
            event = {"event": "harness_loaded", "run_id": run_id, "step_id": "load", "sha256": harness_hash}
            records.append({
                "task_id": task["id"], "task_sha256": task_digest(task),
                "harness_sha256": harness_hash, "run_id": run_id,
                "source": {"provider": "langfuse", "ref": run_id}, "stdout": "{}", "events": [event],
            })

        history.write_text("\n".join(map(json.dumps, records)))
        self.assertEqual(len(load_history(history, tasks)), 2)
        records[1]["source"]["provider"] = "jsonl"
        history.write_text("\n".join(map(json.dumps, records)))
        with self.assertRaisesRegex(ValueError, "different source provider"):
            load_history(history, tasks)
        records[1]["source"]["provider"] = "langfuse"
        records[1]["events"].append({**records[1]["events"][0], "event": "ledger_total"})
        history.write_text("\n".join(map(json.dumps, records)))
        with self.assertRaisesRegex(ValueError, "duplicate step IDs"):
            load_history(history, tasks)

    def test_imported_trace_can_teach_and_draft_without_replay(self):
        task = load_json(EXAMPLE / "tasks.json")["train"][0]
        harness_hash = sha256(EXAMPLE / "project/SKILL.md")
        source = {"provider": "langfuse", "ref": "trace-fixture-001"}
        history = self.root / "history.jsonl"
        history.write_text(json.dumps({
            "task_id": task["id"], "task_sha256": task_digest(task), "harness_sha256": harness_hash,
            "run_id": "prior-1", "source": source, "stdout": '{"total":126,"currency":"TWD"}',
            "events": [
                {"event": "harness_loaded", "step_id": "load", "run_id": "prior-1", "sha256": harness_hash},
                {"event": "ledger_total", "step_id": "sum", "run_id": "prior-1", "total": 126},
            ],
        }) + "\n", encoding="utf-8")
        draft, report = self.run_engine(
            "wikiskill", self.config("wikiskill", history_only=True, trace_jsonl=str(history)),
        )
        self.assertEqual(report["status"], "draft")
        self.assertEqual(report["effectiveness"], "unverified")
        result = json.loads(self.cli("lesson", "inspect", "--run", draft, "draft:1").stdout)
        self.assertEqual(result["evidence"][0]["source"], source)
        self.assertEqual(result["effectiveness"], "unverified")
        self.cli("evaluate", "--run", draft, succeeds=False)

        if not os.environ.get(ENGINE_ENV["wikiskill"]):
            return
        replay, _ = self.run_engine(
            "wikiskill", self.config("wikiskill", trace_jsonl=str(history)),
        )
        lessons = json.loads(self.cli("lesson", "export", "--run", replay).stdout)
        reused = next(row for row in lessons[0]["evidence"] if row["run_id"] == "prior-1")
        self.assertEqual(reused["source"], source)
        self.assertTrue((replay / reused["trace"]).is_file())
