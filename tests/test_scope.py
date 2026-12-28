"""Check that program files cannot be changed at any of the three checkpoints."""

import tempfile
import unittest
from pathlib import Path

from agent_auto_tuning.review.adoption import apply
from agent_auto_tuning.review.artifacts import fingerprint
from agent_auto_tuning.runtime.commands import load_json, write_json
from agent_auto_tuning.runtime.scope import ScopeViolation, assemble, check_directory, check_tree, is_editable

BASE = {
    "systemprompt.md": "base\n", "scripts/sum.py": "print(1)\n",
    "skills/ledger/SKILL.md": "skill\n", "skills/ledger/scripts/run.py": "print(2)\n",
    "plugin/guard.ts": "export {}\n", "hooks.json": "{}\n",
}
COUNTEREXAMPLES = {
    "add script": ("scripts/new.py", "x"),
    "modify script": ("scripts/sum.py", "print(9)\n"),
    "remove script": ("scripts/sum.py", None),
    "add skill script": ("skills/ledger/scripts/new.py", "x"),
    "modify skill script": ("skills/ledger/scripts/run.py", "x"),
    "modify hooks": ("hooks.json", '{"PreToolUse": []}'),
    "remove hooks": ("hooks.json", None),
    "add plugin": ("plugin/new.ts", "x"),
    "modify plugin": ("plugin/guard.ts", "x"),
    "unknown file type": ("settings.toml", "x"),
    "nested always-on name": ("extra/systemprompt.md", "x"),
    "case variant": ("SYSTEMPROMPT.md", "x"),
}


def write(root, tree):
    for path, text in tree.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    return root


def variant(path, text):
    tree = {key: value for key, value in BASE.items() if key != path}
    return tree if text is None else {**tree, path: text}


class ScopeTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_only_instructions_and_tool_guidance_are_editable(self):
        for path in ("systemprompt.md", "guardrails.md", "LongTermMEMORY.md", "tool_descriptions/tool_guidance.md",
                     "skills/a-b/SKILL.md", "sub_agents/reviewer/AGENT.md"):
            self.assertTrue(is_editable(path), path)
        for path in ("scripts/README.md", "skills/a/b/SKILL.md", "skills/../SKILL.md", "systemprompt.md\n"):
            self.assertFalse(is_editable(path), path)

    def test_counterexamples_are_rejected_as_trees_and_directories(self):
        before = write(self.root / "before", BASE)
        for index, (name, (path, text)) in enumerate(COUNTEREXAMPLES.items()):
            with self.subTest(name):
                tree = variant(path, text)
                with self.assertRaises(ScopeViolation) as caught:
                    check_tree(BASE, tree)
                self.assertEqual([row["path"] for row in caught.exception.violations], [path])
                if name == "case variant":
                    continue  # The same file on a case-insensitive disk.
                with self.assertRaises(ScopeViolation) as caught:
                    check_directory(before, write(self.root / f"after-{index}", tree))
                self.assertEqual([row["path"] for row in caught.exception.violations], [path])

    def test_executable_bits_and_links_are_rejected(self):
        before = write(self.root / "before", BASE)
        after = write(self.root / "after", BASE)
        (after / "systemprompt.md").chmod(0o755)
        with self.assertRaises(ScopeViolation):
            check_directory(before, after)
        linked = write(self.root / "linked", variant("systemprompt.md", None))
        (linked / "systemprompt.md").symlink_to(before / "systemprompt.md")
        with self.assertRaisesRegex(ValueError, "regular file"):
            check_directory(before, linked)

    def test_assembly_keeps_project_files_and_drops_engine_placeholders(self):
        original = write(self.root / "original", {**BASE, "notes.txt": "mine\n"})
        stubs = {"scripts/README.md": "stub", "guardrails.md": ""}
        native = write(self.root / "native", {**BASE, **stubs})
        after = write(self.root / "after", {
            **BASE, **stubs, "systemprompt.md": "better\n", "skills/new/SKILL.md": "new\n",
        })
        result = assemble(original, native, after, self.root / "result")
        self.assertEqual((result / "notes.txt").read_text(), "mine\n")
        self.assertEqual((result / "systemprompt.md").read_text(), "better\n")
        self.assertTrue((result / "skills/new/SKILL.md").is_file())
        self.assertFalse((result / "scripts/README.md").exists())
        self.assertFalse((result / "guardrails.md").exists())

    def _run_with(self, name, tree):
        root = self.root / name
        write(root / "initial/harness", BASE)
        write(root / "candidate", tree)
        # Pretend validation and holdout passed, so only the last scope check can stop the candidate.
        rules, version = {"holdout": {}}, fingerprint(root / "candidate")
        report = {"status": "complete", "source_preserved": True, "initial_project": "initial", "run_id": name,
                  "settings": {"acceptance": rules},
                  "selection": {"status": "selected", "candidate_id": "task:seq", "fingerprint": version}}
        (root / "evaluations/one").mkdir(parents=True)
        write_json(root / "evaluations/one/report.json", {
            "run_id": name, "candidate_id": "task:seq", "candidate_fingerprint": version, "eval_id": "one",
            "acceptance": {"status": "passed", "rules": rules},
        })
        return root, report, {"id": "task:seq", "target": "harness", "source": "candidate"}

    def test_apply_rejects_program_changes_without_an_earlier_check(self):
        for index, (name, (path, text)) in enumerate(COUNTEREXAMPLES.items()):
            if name == "case variant":
                continue
            with self.subTest(name):
                root, report, candidate = self._run_with(f"run-{index}", variant(path, text))
                target = self.root / f"target-{index}"
                write(target / "harness", BASE)
                before = fingerprint(target / "harness")
                with self.assertRaises(ScopeViolation):
                    apply(root, report, candidate, target)
                self.assertEqual(fingerprint(target / "harness"), before)
                receipt = load_json(next(root.glob("adoptions/*/receipt.json")))
                self.assertEqual(receipt["status"], "failed")
                self.assertEqual(receipt["violations"][0]["path"], path)
                self.assertIn("before-apply", (root / "scope-rejections.jsonl").read_text())

    def test_apply_writes_a_permitted_change(self):
        root, report, candidate = self._run_with("good", {**BASE, "systemprompt.md": "better\n"})
        target = self.root / "target"
        write(target / "harness", BASE)
        apply(root, report, candidate, target)
        self.assertEqual((target / "harness/systemprompt.md").read_text(), "better\n")


if __name__ == "__main__":
    unittest.main()
