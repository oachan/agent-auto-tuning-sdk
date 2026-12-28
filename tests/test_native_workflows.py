"""End-to-end checks against the actual pinned upstream implementations."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_auto_tuning.review.artifacts import assemble_candidates, native_artifacts
from agent_auto_tuning.runtime.commands import load_json, sha256, write_json
from agent_auto_tuning.history import load_history, task_digest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "agent_auto_tuning/ledger_example"
ENGINE_ENV = {
    "harness2": "AGENT_TUNE_TEST_HARNESS2",
    "wikiskill": "AGENT_TUNE_TEST_WIKISKILL",
}
GATED = {
    "budget": {"max_usd": 0, "estimates_usd": {
        name: 0 for name in ("agent_command", "editor_command", "selection_command", "evaluation_command")}},
    "acceptance": {"holdout": {"min_additional_correct": 1, "repeats": 1}},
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

    def compare(self, root, candidate, expected, repeats=2):
        path = self.cli("evaluate", "--run", root, "--candidate", candidate, "--repeats", repeats)
        result = load_json(path.stdout.strip())
        self.assertEqual(result["paired_comparisons"], 2 * repeats)
        self.assertEqual({row["task_id"] for row in result["cases"]}, {
            "ledger-holdout-1", "ledger-holdout-2",
        })
        self.assertEqual([row["comparison"] for row in result["cases"]], expected * repeats)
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
                self.assertEqual(status["selection"]["status"], "selected")
                result = self.cli("evaluate", "--run", root, "--summary")
                self.assertIn("Acceptance: passed", result.stderr)
                self.assertIn("ledger-holdout-1 #1: improved", result.stderr)
                self.assertIn("Paired: 2/2", result.stderr)
                evaluation = load_json(result.stdout.strip())
                self.assertEqual(evaluation["evaluator"]["version"], "json-fields-v1")
                self.assertEqual([case["comparison"] for case in evaluation["cases"]], ["improved", "unchanged"])
                self.assertEqual(evaluation["cases"][0]["baseline"]["status"], "wrong_answer")
                self.assertEqual(evaluation["cases"][0]["candidate"]["status"], "scored")

    def test_harness2_probes_reviews_a_cited_lesson_and_applies(self):
        config = self.config("harness2", **GATED)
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

        candidate = report["selection"]["candidate_id"]
        self.assertEqual([row["status"] for row in report["selection"]["candidates"]], ["passed", "duplicate"])
        diff = self.cli("diff", "--run", root, "--candidate", candidate).stdout
        self.assertIn("-Include only positive", diff)
        self.assertIn("+Include all signed", diff)
        target = self.root / "target-h2"
        shutil.copytree(EXAMPLE / "project", target)
        early = self.cli("apply", "--run", root, "--target", target, succeeds=False)
        self.assertIn("no holdout result yet", early.stderr)
        self.compare(root, candidate, ["improved", "unchanged"], repeats=1)
        other = self.cli("apply", "--run", root, "--candidate", "ledger-train-2:seq", "--target", target, succeeds=False)
        self.assertIn("Validation froze", other.stderr)
        applied = self.cli("apply", "--run", root, "--candidate", candidate, "--target", target)
        receipt = load_json(applied.stdout.strip())
        self.assertEqual(receipt["status"], "applied")
        self.assertIn("signed", (target / "harness/systemprompt.md").read_text())
        self.assertIn("positive", (Path(receipt["backup"]) / "systemprompt.md").read_text())
        self.assertIn("positive", (EXAMPLE / "project/harness/systemprompt.md").read_text())

    def scripted_editor(self, body):
        """Wrap the example editor so a test can add an extra edit."""
        path = self.root / "editor.py"
        path.write_text(
            "import json, subprocess, sys\nfrom pathlib import Path\nraw = sys.stdin.read()\n"
            "label = json.loads(raw).get('label', '')\n"
            f"out = subprocess.run([sys.executable, {str(EXAMPLE / 'command.py')!r}, 'editor', 'candidate'],"
            " input=raw, text=True, capture_output=True, check=True).stdout\n"
            f"{body}\nprint(out)\n"
        )
        return [sys.executable, str(path)]

    def test_harness2_rejects_code_edits_before_any_trial_runs_them(self):
        self.config("harness2")  # Skip early when the pinned engine is not available.
        project = self.root / "project"
        shutil.copytree(EXAMPLE / "project", project)
        (project / "harness/scripts").mkdir()
        (project / "harness/scripts/helper.py").write_text("print('original')\n")
        (project / "harness/notes.txt").write_text("not known to the engine\n")
        edits = {
            "add": "Path('harness/scripts/new.py').write_text('print(1)')",
            "modify": "Path('harness/scripts/helper.py').write_text('print(2)')",
            "remove": "Path('harness/scripts/helper.py').unlink(missing_ok=True)",
            "plugin": "Path('harness/plugin/new.ts').write_text('export {}')",
        }
        for name, edit in edits.items():
            with self.subTest(name):
                editor = self.scripted_editor(f"if label.startswith('inv'):\n    {edit}")
                config = self.config("harness2", name, project=str(project), editor_command=editor, **GATED)
                root, report = self.run_engine("harness2", config)
                self.assertEqual(report["status"], "complete", report.get("error"))
                rejections = [json.loads(line) for line in
                              (root / "native/scope-rejections.jsonl").read_text().splitlines()]
                self.assertEqual({row["checkpoint"] for row in rejections}, {"before-execution"})
                self.assertTrue(all(row["candidate"]["label"].startswith("inv") for row in rejections))
                for workspace in root.glob("native/executions/**/.agent-tune-harness"):
                    self.assertEqual((workspace / "scripts/helper.py").read_text(), "print('original')\n")
                    self.assertFalse((workspace / "scripts/new.py").exists())
                    self.assertFalse((workspace / "plugin").exists())

        # The composed candidate stayed in scope, so it applies without touching other files.
        target = self.root / "scoped-target"
        shutil.copytree(project, target)
        candidate = "ledger-train-1:seq"
        self.cli("evaluate", "--run", root)
        self.cli("apply", "--run", root, "--candidate", candidate, "--target", target)
        self.assertIn("signed", (target / "harness/systemprompt.md").read_text())
        self.assertEqual((target / "harness/notes.txt").read_text(), "not known to the engine\n")
        self.assertEqual(sorted(path.name for path in (target / "harness").rglob("*") if path.is_file()),
                         ["helper.py", "notes.txt", "systemprompt.md"])

    def test_second_checkpoint_blocks_a_native_candidate_the_engine_let_through(self):
        root, report = self.run_engine("harness2", self.config("harness2"))
        candidates, _ = native_artifacts(root, report)
        script = root / candidates[0]["source"] / "scripts/late.py"
        script.write_text("print(1)")
        shutil.rmtree(root / "candidates")
        report["candidate_fingerprints"], report["rejected_candidates"] = assemble_candidates(root, report)
        write_json(root / "report.json", report)
        blocked = candidates[0]["id"]
        self.assertEqual(report["rejected_candidates"], {blocked: [{"path": "scripts/late.py", "change": "added"}]})
        for action in (["evaluate"], ["apply", "--target", self.root]):
            result = self.cli(*action, "--run", root, "--candidate", blocked, succeeds=False)
            self.assertIn("scripts/late.py", result.stderr)
        self.assertIn("late.py", self.cli("diff", "--run", root, "--candidate", blocked).stdout)

    def test_budget_stop_leaves_an_incomplete_run_that_cannot_be_applied(self):
        for engine in ENGINE_ENV:
            with self.subTest(engine):
                estimates = {name: 0 for name in ("editor_command", "selection_command", "evaluation_command")}
                priced = [sys.executable, "-c", (
                    "import json, subprocess, sys; out = json.loads(subprocess.run("
                    f"[sys.executable, {str(EXAMPLE / 'command.py')!r}, 'agent'], stdin=sys.stdin,"
                    " capture_output=True, check=True).stdout);"
                    " print(json.dumps({**out, 'usage': {'cost_usd': 1}}))"
                )]
                config = self.config(engine, agent_command=priced, budget={
                    "max_usd": 2, "estimates_usd": {**estimates, "agent_command": 1},
                })
                result = self.cli("run", "--engine", engine, "--config", config, succeeds=False)
                root = Path(result.stdout.splitlines()[-1])
                report = load_json(root / "report.json")
                self.assertEqual(report["status"], "incomplete")
                self.assertIn("Budget stop", report["error"])
                self.assertEqual(report["spending"]["used_usd"], 2)
                self.cli("apply", "--run", root, "--target", self.root, succeeds=False)

    def test_wikiskill_accepts_and_rejects_distinct_candidates(self):
        root, report = self.run_engine("wikiskill", self.config("wikiskill", **GATED))
        self.assertEqual(report["status"], "complete")
        native = load_json(root / "native/native-report.json")
        self.assertEqual(native["rounds"][0]["verdict"], "ACCEPT")
        self.assertEqual(native["retained_score"], 1)
        exported = json.loads(self.cli("lesson", "export", "--run", root).stdout)
        self.assertEqual(exported[0]["usage"]["status"], "cited")
        self.assertEqual(exported[0]["candidates"], ["round:1"])
        self.assertTrue(all((root / row["trace"]).is_file() for row in exported[0]["evidence"]))
        self.compare(root, "round:1", ["improved", "unchanged"], repeats=1)

        target = self.root / "target-wiki"
        shutil.copytree(EXAMPLE / "project", target)
        (target / "SKILL.md").write_text("# User edit")
        self.cli("apply", "--run", root, "--target", target, succeeds=False)
        self.assertEqual((target / "SKILL.md").read_text(), "# User edit")
        shutil.copy2(EXAMPLE / "project/SKILL.md", target / "SKILL.md")
        receipt = load_json(self.cli("apply", "--run", root, "--target", target).stdout.strip())
        self.assertIn("signed", (target / "SKILL.md").read_text())
        self.assertIn("positive", Path(receipt["backup"]).read_text())

        rejected, report = self.run_engine("wikiskill", self.config("wikiskill", "tie", **GATED))
        self.assertEqual(report["selection"]["status"], "none")
        for action in (["evaluate"], ["apply", "--target", target]):
            self.assertIn("The original stays", self.cli(*action, "--run", rejected, succeeds=False).stderr)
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

    def test_start_check_stops_before_the_engine_unless_the_original_fails(self):
        for engine in ENGINE_ENV:
            with self.subTest(engine):
                self.config(engine)  # Skip early when the pinned engine is not available.
                project = self.root / f"solved-{engine}"
                shutil.copytree(EXAMPLE / "project", project)
                for name in ("SKILL.md", "harness/systemprompt.md"):
                    (project / name).write_text("Include all signed amounts, including negative amounts.\n")
                editor = [sys.executable, "-c", "raise SystemExit('the editor must not run')"]
                config = self.config(engine, "solved", project=str(project), editor_command=editor, **GATED)
                root, report = self.run_engine(engine, config)
                self.assertEqual(report["status"], "stopped")
                self.assertEqual(report["start_check"]["status"], "all_passed")
                self.assertFalse(list((root / "native").glob("*")))
                self.assertFalse(list(root.glob("**/holdout-usage.jsonl")))
                status = json.loads(self.cli("status", "--run", root).stdout)
                self.assertEqual(status["start_check"]["runs"], 2)
                for action in (["diff"], ["evaluate"], ["apply", "--target", self.root]):
                    blocked = self.cli(*action, "--run", root, succeeds=False)
                    self.assertIn("tuning did not start", blocked.stderr)

                # Without registered rules the engine still starts, as in earlier versions.
                old = self.config(engine, "old", project=str(project), editor_command=editor)
                result = self.cli("run", "--engine", engine, "--config", old, succeeds=False)
                report = load_json(Path(result.stdout.splitlines()[-1]) / "report.json")
                self.assertNotIn("start_check", report)

                broken = self.config(engine, "broken", evaluation_command=[sys.executable, "-c", "raise SystemExit(1)"],
                                     editor_command=editor, **GATED)
                result = self.cli("run", "--engine", engine, "--config", broken, succeeds=False)
                report = load_json(Path(result.stdout.splitlines()[-1]) / "report.json")
                self.assertEqual((report["status"], report["start_check"]["status"]), ("incomplete", "undetermined"))
                self.assertIn("evaluation_error", result.stderr)

    def test_start_check_scores_never_reach_the_engine_or_editor(self):
        marker = "private-training-feedback"
        scorer = self.root / "scorer.py"
        scorer.write_text(
            "import subprocess, sys, json\n"
            f"out = subprocess.run([sys.executable, {str(EXAMPLE / 'command.py')!r}, 'score'],"
            " stdin=sys.stdin, text=True, capture_output=True, check=True).stdout\n"
            f"print(json.dumps({{**json.loads(out), 'feedback': {marker!r}}}))\n"
        )
        for engine in ENGINE_ENV:
            with self.subTest(engine):
                config = self.config(engine, evaluation_command=[sys.executable, str(scorer)], **GATED)
                root, report = self.run_engine(engine, config)
                self.assertEqual(report["start_check"]["status"], "failures_found")
                self.assertIn(marker, (root / "start-check/report.json").read_text())
                for path in (root / "native").rglob("*"):
                    if path.is_file():
                        self.assertNotIn(marker.encode(), path.read_bytes(), path)

    def test_harness2_with_a_manual_rule_and_failing_holdout(self):
        self.config("harness2")  # Skip early when the pinned engine is not available.
        manual = self.root / "manual"
        shutil.copytree(EXAMPLE / "project/harness", manual)
        (manual / "systemprompt.md").write_text("Include all signed amounts, including negative amounts.\n")
        for name, needed, status in (("met", 1, "passed"), ("missed", 2, "failed")):
            with self.subTest(name):
                rules = {"holdout": {"min_additional_correct": needed, "repeats": 1, "manual_rule": str(manual)}}
                root, _ = self.run_engine("harness2", self.config("harness2", name, **{**GATED, "acceptance": rules}))
                result = load_json(self.cli("evaluate", "--run", root).stdout.strip())
                self.assertEqual(result["acceptance"]["status"], status)
                self.assertEqual("manual_rule_cases" in result, status == "passed")
                target = self.root / f"target-{name}"
                shutil.copytree(EXAMPLE / "project", target)
                self.cli("apply", "--run", root, "--target", target, succeeds=status == "passed")
                changed = "signed" in (target / "harness/systemprompt.md").read_text()
                self.assertEqual(changed, status == "passed")
        (manual / "scripts").mkdir()
        (manual / "scripts/convert.py").write_text("print(1)")
        config = self.config("harness2", "code", **{**GATED, "acceptance": rules})
        self.assertIn("scripts/convert.py", self.cli("run", "--engine", "harness2", "--config", config, succeeds=False).stderr)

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
