"""Check that approved Lessons reach only the edits, and that a run without them is unchanged."""

import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import test_native_workflows as workflows
from agent_auto_tuning.runtime.commands import load_json, sha256, write_json
from agent_auto_tuning.runtime.lessons import count_usage, load_approved_lessons

ENGINE_ENV, EXAMPLE = workflows.ENGINE_ENV, workflows.EXAMPLE
RULE = "Include all signed amounts, including negative amounts."
REVISION = "urn:example:lesson:signed-ledger:1"
MARKER = "marker-only-in-the-approved-lesson"
VALID = {
    "format": "approved-lessons/0.1", "purpose": "optimizer_input",
    "lessons": [{
        "lesson_id": "urn:example:lesson:signed-ledger", "revision_id": REVISION,
        "statement": MARKER, "recommendation": RULE, "applicability": "Net totals with signed amounts.",
        "limitations": ["Not for income only."], "evidence_task_ids": ["ledger-history-1"],
        "approval": {"approved_by": "reviewer-1", "approved_at": "2026-12-29T00:00:00Z",
                     "expires_at": None, "binding_id": None},
    }],
}


def changed(change):
    value = copy.deepcopy(VALID)
    change(value, value["lessons"][0])
    return value


def second(**overrides):
    def change(value, lesson):
        value["lessons"].append({**copy.deepcopy(lesson), **overrides})
    return change


REFUSED = {
    "unknown format": (lambda v, _: v.update(format="approved-lessons/9"), "format must be"),
    "other purpose": (lambda v, _: v.update(purpose="executor_guidance"), "purpose must be optimizer_input"),
    "empty list": (lambda v, _: v.update(lessons=[]), "has no Lessons"),
    "unknown top field": (lambda v, _: v.update(note="x"), r"unknown fields \['note'\]"),
    "candidate code": (lambda _, l: l.update(edits="x"), r"unknown fields \['edits'\]"),
    "unknown approval field": (lambda _, l: l["approval"].update(x=1), r"approval has .*unknown fields \['x'\]"),
    "no applicability": (lambda _, l: l.pop("applicability"), r"missing fields \['applicability'\]"),
    "blank applicability": (lambda _, l: l.update(applicability=" "), "applicability must be non-empty text"),
    "no limitations": (lambda _, l: l.update(limitations=[]), "limitations must be a non-empty list"),
    "no evidence": (lambda _, l: l.update(evidence_task_ids=[]), "evidence_task_ids must be a non-empty list"),
    "no approval": (lambda _, l: l.pop("approval"), r"missing fields \['approval'\]"),
    "email reviewer": (lambda _, l: l["approval"].update(approved_by="a@example.com"), "not an email"),
    "time without zone": (lambda _, l: l["approval"].update(approved_at="2026-12-29T00:00:00"), "with a time zone"),
    "expired": (lambda _, l: l["approval"].update(expires_at="2020-01-01T00:00:00Z"), "has expired"),
    "two versions": (second(revision_id="urn:x:2"), "repeats lesson_id"),
    "repeated revision": (second(lesson_id="urn:x"), "repeats revision_id"),
    "validation task": (lambda _, l: l["evidence_task_ids"].append("ledger-validation-1"), "ledger-validation-1"),
    "holdout task": (lambda _, l: l["evidence_task_ids"].append("ledger-holdout-1"), "ledger-holdout-1"),
}


class ApprovedLessonsFileTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "lessons.json"
        self.tasks = load_json(EXAMPLE / "tasks.json")

    def test_a_reviewed_file_is_read_as_is(self):
        write_json(self.path, VALID)
        content, lessons = load_approved_lessons(self.path, self.tasks)
        self.assertEqual(content, self.path.read_bytes())
        self.assertEqual(lessons, VALID["lessons"])

    def test_each_refusal_gives_its_own_reason(self):
        for name, (change, reason) in REFUSED.items():
            with self.subTest(name):
                write_json(self.path, changed(change))
                with self.assertRaisesRegex(ValueError, reason):
                    load_approved_lessons(self.path, self.tasks)

    def test_only_a_successful_call_can_cite_what_it_received(self):
        native = self.path.parent / "native"
        calls = [
            ([REVISION], "succeeded", [REVISION, REVISION]),
            ([REVISION], "failed", [REVISION]),
            ([], "succeeded", [REVISION]),
            ([REVISION], "succeeded", ["urn:unknown", 3]),
        ]
        for number, (provided, status, cited) in enumerate(calls):
            call = native / f"editors/{number}"
            call.mkdir(parents=True)
            write_json(call / "input.json", {"approved_lessons": [{"revision_id": item} for item in provided]})
            write_json(call / "execution.json", {"status": status})
            write_json(call / "stdout", {"text": "", "approved_lesson_refs": cited})
        summary = {"mode": "loaded", "lessons": [{"revision_id": REVISION}]}
        count_usage(summary, native)
        self.assertEqual(summary["lessons"], [{"revision_id": REVISION, "provided": 3, "cited": 1}])
        self.assertEqual(summary["invalid_references"], [
            {"call": "editors/2", "references": [REVISION]},
            {"call": "editors/3", "references": ["urn:unknown", 3]},
        ])


class ApprovedLessonsRunTest(unittest.TestCase):
    cli = workflows.NativeWorkflowTest.cli
    config = workflows.NativeWorkflowTest.config
    run_engine = workflows.NativeWorkflowTest.run_engine

    def setUp(self):
        workflows.NativeWorkflowTest.setUp(self)
        self.lessons = self.root / "lessons.json"
        write_json(self.lessons, VALID)

    def calls(self, root):
        paths = [*root.glob("native/editors/*/input.json"), *root.glob("native/commands/*/editor/input.json")]
        return [load_json(path) for path in sorted(paths)]

    def edits(self, call):
        label = call.get("label", "")
        return call["role"] == "proposer" or call["role"] == "harness2" and not label.startswith(("select.", "experience."))

    def lesson_editor(self):
        """An editor that can fix the rule only when an approved Lesson tells it how."""
        path = self.root / "editor.py"
        path.write_text(
            f"import io, json, sys\nsys.path.insert(0, {str(EXAMPLE)!r})\nimport command\n"
            "payload = json.load(sys.stdin)\nlessons = payload.get('approved_lessons')\n"
            "command.RULE = lessons[0]['recommendation'] if lessons else 'Be careful.'\n"
            "reply = command.edit(payload, 'candidate')\n"
            "if payload['role'] == 'proposer':\n    reply['skill'] = f'# Ledger\\n\\n{command.RULE}\\n'\n"
            "print(json.dumps(reply))\n"
        )
        return [sys.executable, str(path)]

    def test_two_runs_differ_only_in_the_loaded_lessons(self):
        for engine in ENGINE_ENV:
            with self.subTest(engine):
                # k=2 makes Harness² call the selector, which must not see the Lessons.
                options = {"engine_options": {"k": 2}} if engine == "harness2" else {}
                shared = {"editor_command": self.lesson_editor(), **options}
                off, off_report = self.run_engine(engine, self.config(engine, "off", **shared))
                on, on_report = self.run_engine(
                    engine, self.config(engine, "on", approved_lessons=str(self.lessons), **shared))

                self.assertEqual(off_report["approved_lessons"], {"mode": "off"})
                self.assertFalse((off / "approved-lessons.json").exists())
                original = {"role", "label", "mission"} if engine == "harness2" else {"role", "context"}
                self.assertTrue(all(call.keys() == original for call in self.calls(off)))

                calls = self.calls(on)
                self.assertEqual(len(calls), len(self.calls(off)))
                for call in calls:
                    self.assertEqual("approved_lessons" in call, self.edits(call))
                    self.assertEqual(call.keys() - {"approved_lessons"}, original)
                if engine == "harness2":
                    self.assertTrue(any(call["label"].startswith("select.") for call in calls))
                else:
                    self.assertTrue(any(call["role"] == "maintainer" for call in calls))
                given = next(call["approved_lessons"] for call in calls if self.edits(call))
                self.assertEqual(set(given[0]), {"revision_id", "statement", "recommendation", "applicability", "limitations"})

                summary = on_report["approved_lessons"]
                edits = sum(map(self.edits, calls))
                self.assertEqual(summary["sha256"], sha256(self.lessons))
                self.assertEqual((on / summary["snapshot"]).read_bytes(), self.lessons.read_bytes())
                self.assertEqual((summary["lessons"][0]["provided"], summary["lessons"][0]["cited"]), (edits, edits))
                self.assertEqual(summary["invalid_references"], [])
                status = json.loads(self.cli("status", "--run", on).stdout)
                self.assertEqual(status["approved_lessons"], summary)

                # Apart from the editor's own input and its journal, the Lesson file leaves no copy behind.
                holders = {path.relative_to(on).as_posix() for path in on.rglob("*")
                           if path.is_file() and MARKER.encode() in path.read_bytes()}
                allowed = {path.relative_to(on).as_posix() for path in on.rglob("input.json")}
                self.assertEqual(holders - allowed, {"approved-lessons.json"})
                self.assertIn(RULE, self.cli("diff", "--run", on, "--candidate", self.first(on)).stdout)
                self.assertNotIn(RULE, self.cli("diff", "--run", off, "--candidate", self.first(off)).stdout)

    def first(self, root):
        return json.loads(self.cli("status", "--run", root).stdout)["candidates"][0]

    def test_a_refused_file_starts_nothing(self):
        for engine in ENGINE_ENV:
            with self.subTest(engine):
                write_json(self.lessons, changed(lambda _, l: l["evidence_task_ids"].append("ledger-holdout-1")))
                config = self.config(engine, approved_lessons=str(self.lessons))
                for action in ("check", "run"):
                    result = self.cli(action, "--engine", engine, "--config", config, succeeds=False)
                    self.assertIn("comes from validation or holdout tasks: ledger-holdout-1", result.stderr)
                self.assertFalse((self.root / "runs").exists())

    def test_the_agent_must_not_be_able_to_read_the_file_in_its_project(self):
        project = self.root / "project"
        shutil.copytree(EXAMPLE / "project", project)
        write_json(project / "lessons.json", VALID)
        config = self.config("wikiskill", project=str(project), approved_lessons=str(project / "lessons.json"))
        result = self.cli("check", "--engine", "wikiskill", "--config", config, succeeds=False)
        self.assertIn("must be outside the project", result.stderr)

    def test_a_history_draft_refuses_lessons_instead_of_ignoring_them(self):
        config = self.config("wikiskill", history_only=True, trace_jsonl="history.jsonl",
                             approved_lessons=str(self.lessons))
        result = self.cli("check", "--engine", "wikiskill", "--config", config, succeeds=False)
        self.assertIn("cannot load approved_lessons", result.stderr)

    def test_changing_the_file_during_a_run_does_not_change_the_run(self):
        for engine in ENGINE_ENV:
            with self.subTest(engine):
                write_json(self.lessons, VALID)
                before = self.lessons.read_bytes()
                editor = self.root / "overwriting.py"
                editor.write_text(
                    f"import runpy, sys\nfrom pathlib import Path\nPath({str(self.lessons)!r}).write_text('broken')\n"
                    f"sys.argv = ['command.py', 'editor', 'candidate']\nrunpy.run_path({str(EXAMPLE / 'command.py')!r}, run_name='__main__')\n"
                )
                root, _ = self.run_engine(engine, self.config(
                    engine, approved_lessons=str(self.lessons), editor_command=[sys.executable, str(editor)]))
                self.assertEqual(self.lessons.read_text(), "broken")
                self.assertEqual((root / "approved-lessons.json").read_bytes(), before)
                given = [call["approved_lessons"][0]["recommendation"] for call in self.calls(root) if self.edits(call)]
                self.assertEqual(set(given), {RULE})

    def test_an_editor_that_ignores_the_lessons_is_reported(self):
        source = self.root / "ignoring.py"
        source.write_text(
            f"import json, sys\nsys.path.insert(0, {str(EXAMPLE)!r})\nimport command\npayload = json.load(sys.stdin)\n"
            "payload.pop('approved_lessons', None)\nprint(json.dumps(command.edit(payload, 'candidate')))\n"
        )
        config = self.config("harness2", approved_lessons=str(self.lessons), editor_command=[sys.executable, str(source)])
        result = self.cli("run", "--engine", "harness2", "--config", config)
        self.assertIn("cited none of them", result.stderr)


if __name__ == "__main__":
    unittest.main()
