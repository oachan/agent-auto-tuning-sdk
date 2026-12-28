"""Check that case records stay complete, honest about gaps and reviewed by a person."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from agent_auto_tuning.cases import add_case, load_cases, review_case, summarize
from agent_auto_tuning.cli import main
from agent_auto_tuning.runtime.commands import load_json, write_json


class CaseTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.store = self.base / "store"
        (self.base / "harness").mkdir()
        (self.base / "harness/systemprompt.md").write_text("Original rules")
        (self.base / "answer.md").write_text("Wrong answer")

    def draft(self, case_id, outcome="failed", cause="instructions", **changes):
        verdict = {"outcome": outcome, "reason": "A list item is missing", "criteria_version": "v1", "judge": "person"}
        if outcome == "failed":
            verdict["cause"] = cause
        path = self.base / f"{case_id}.json"
        write_json(path, {
            "id": case_id, "task_type": "convert", "sampling": "failure", "instruction": "Convert the page.",
            "input": {"page": "text"}, "harness": "harness", "model": "model-1", "tools": ["fetch"],
            "environment": "app 1.0", "run_id": f"run-{case_id}", "output": "text", "output_files": "answer.md",
            "trace": {"project_id": "p", "trace_id": case_id, "snapshot_id": "s"}, "verdict": verdict, **changes,
        })
        return path

    def add(self, case_id, *args, confirm=True, **changes):
        folder, unknown = add_case(self.store, self.draft(case_id, *args, **changes))
        if confirm:
            review_case(self.store, case_id, decision="confirmed", reviewer="person", redacted=True)
        return folder, unknown

    def cases(self):
        return {case["id"]: case for case in load_cases(self.store)}

    def test_files_are_copied_and_missing_facts_are_listed(self):
        folder, unknown = self.add("a", confirm=False, model=None, tools=None)
        self.assertEqual(unknown, ["input_files", "model", "tools"])
        (self.base / "harness/systemprompt.md").write_text("Changed later")
        self.assertEqual((folder / "harness/systemprompt.md").read_text(), "Original rules")
        self.assertEqual((folder / "output_files/answer.md").read_text(), "Wrong answer")
        self.assertEqual(self.cases()["a"]["blockers"], ["review: pending", "unknown: model"])
        self.assertEqual([path.name for path in self.store.iterdir()], ["a"])

    def test_invalid_drafts_leave_nothing_behind(self):
        verdict = {"outcome": "failed", "reason": "r", "criteria_version": "v1", "judge": "person"}
        self.add("a", confirm=False)
        link = self.base / "link"
        link.symlink_to(self.base / "harness")
        for message, changes in {
            "Unknown case fields: note": {"note": "x"},
            "id must use": {"id": "../b"},
            "sampling must be": {"sampling": "chosen"},
            "verdict.cause must be": {"verdict": verdict},
            "failed cases only": {"verdict": {**verdict, "outcome": "passed", "cause": "model"}},
            "trace must hold": {"trace": {"trace_id": "t"}},
            "already recorded as case a": {"run_id": "run-a"},
            "Case already exists": {"id": "a"},
            "symbolic link": {"harness": "link"},
            "must not contain the case store": {"harness": "."},
        }.items():
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                add_case(self.store, self.draft("b", **changes))
        with self.assertRaises(FileNotFoundError):
            add_case(self.store, self.draft("b", harness="absent"))
        self.assertEqual([path.name for path in self.store.iterdir()], ["a"])

    def test_confirmation_needs_redaction_and_a_known_outcome(self):
        self.add("a", confirm=False)
        with self.assertRaisesRegex(ValueError, "--redacted"):
            review_case(self.store, "a", decision="confirmed", reviewer="person")
        self.add("b", "unknown", confirm=False)
        with self.assertRaisesRegex(ValueError, "unknown outcome"):
            review_case(self.store, "b", decision="confirmed", reviewer="person", redacted=True)
        review_case(self.store, "b", decision="rejected", reviewer="person")
        self.assertEqual({key: row["review"] for key, row in self.cases().items()}, {"a": "pending", "b": "rejected"})
        with self.assertRaisesRegex(ValueError, "Unknown case"):
            review_case(self.store, "c", decision="rejected", reviewer="person")

    def test_changes_after_review_are_noticed(self):
        folder, _ = self.add("a")
        self.assertEqual(self.cases()["a"]["blockers"], [])
        record = load_json(folder / "case.json")
        write_json(folder / "case.json", {**record, "model": "model-2"})
        self.assertEqual(self.cases()["a"]["blockers"], ["review: changed after review"])
        (folder / "harness/systemprompt.md").write_text("Edited")
        with self.assertRaisesRegex(ValueError, "harness of case a changed"):
            load_cases(self.store)

    def test_only_random_samples_estimate_the_failure_rate(self):
        self.add("fail-1")
        self.add("fail-2", "failed", "tool_guidance")
        self.add("fail-3", "failed", "model")
        self.assertIsNone(summarize(load_cases(self.store))["convert"]["random_sample"]["failure_rate"])
        self.add("random-1", "passed", sampling="random")
        self.add("random-2", "passed", sampling="random")
        self.add("random-3", sampling="random")
        self.add("random-4", "passed", sampling="random")
        self.add("random-5", confirm=False, sampling="random")
        row = summarize(load_cases(self.store))["convert"]
        self.assertEqual(row["tuning_evidence"], ["fail-1", "fail-2", "random-3"])
        self.assertEqual(row["random_sample"], {"confirmed": 4, "failed": 1, "not_counted": 1, "failure_rate": 0.25})
        self.assertEqual((row["cases"], row["pending_review"]), (8, 1))

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["case", *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def test_command_line(self):
        code, out, err = self.cli("add", self.draft("a", model=None), "--store", self.store)
        self.assertEqual((code, out.strip()), (0, str(self.store / "a")))
        self.assertIn("Recorded as unknown: input_files, model", err)
        review = ("review", "a", "--store", self.store, "--decision", "confirmed", "--reviewer", "person")
        with self.assertRaises(SystemExit):
            self.cli(*review)
        self.assertEqual(self.cli(*review, "--redacted")[0], 0)
        listed = json.loads(self.cli("list", "--store", self.store)[1])
        self.assertEqual(listed["cases"][0]["blockers"], ["unknown: model"])
        self.assertEqual(listed["task_types"]["convert"]["tuning_evidence"], [])


if __name__ == "__main__":
    unittest.main()
