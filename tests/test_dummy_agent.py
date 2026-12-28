"""Run the dummy Agent through the whole tuning flow with scripted models."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_auto_tuning.runtime.commands import load_json

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/dummy_agent"
# Stands in for the Claude Code CLI and forwards to the scripted model or editor.
FAKE_CLI = '''#!{python}
import json, subprocess, sys
prompt, option = sys.stdin.read(), lambda name: sys.argv[sys.argv.index(name) + 1]
if option("--tools"):
    script = "fake_editor.py"
    request = {{"label": "experience.x" if "<experience>" in prompt else "inv"}}
else:
    script, request = "fake_model.py", {{"system": option("--system-prompt"), "prompt": prompt}}
reply = json.loads(subprocess.run([sys.executable, {example!r} + "/" + script], input=json.dumps(request),
                                  text=True, capture_output=True, check=True).stdout)
print(json.dumps({{"type": "result", "is_error": False, "result": reply["text"], "total_cost_usd": 0.01}}))
'''


class DummyAgentTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def prepare(self, *args, succeeds=True):
        engine = os.environ.get("AGENT_TUNE_TEST_HARNESS2")
        if not engine:
            self.skipTest("Set AGENT_TUNE_TEST_HARNESS2 to the pinned checkout")
        done = subprocess.run([sys.executable, str(EXAMPLE / "prepare.py"), "--engine-source", engine,
                               "--directory", str(self.root / "trial"), *map(str, args)],
                              capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode == 0, succeeds, done.stderr)
        return done.stdout.strip() if succeeds else done.stderr

    def cli(self, *args):
        done = subprocess.run([sys.executable, "-m", "agent_auto_tuning.cli", *map(str, args)],
                              cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        return Path(done.stdout.strip())

    def run_engine(self, config):
        root = self.cli("run", "--engine", "harness2", "--config", config)
        return root, load_json(root / "report.json")

    def questions(self, rows):
        path = self.root / "questions.jsonl"
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        return path

    def sample(self):
        return [json.loads(line) for line in (EXAMPLE / "sample.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_sample_goes_from_the_start_check_to_adoption(self):
        root, report = self.run_engine(self.prepare())
        self.assertEqual(report["start_check"]["failed_tasks"], ["train-two-step"])
        self.assertEqual(report["selection"]["status"], "selected")
        result = load_json(self.cli("evaluate", "--run", root))
        self.assertEqual(result["acceptance"]["status"], "passed")
        self.assertEqual([row["comparison"] for row in result["cases"]], ["improved"] * 3 + ["unchanged"])
        target = self.root / "target"
        shutil.copytree(EXAMPLE / "project", target)
        self.cli("apply", "--run", root, "--target", target)
        self.assertIn("再次 `search`", (target / "harness/tool_descriptions/tool_guidance.md").read_text())
        self.assertEqual((target / "harness/systemprompt.md").read_bytes(),
                         (EXAMPLE / "project/harness/systemprompt.md").read_bytes())
        # The editor sees the engine's own evidence, never the answers.
        self.assertNotIn("answer", (self.root / "trial/tasks.json").read_text())

    def test_other_questions_stop_when_the_original_is_already_right(self):
        rows = [row for row in self.sample() if row["id"].endswith("one-step")]
        _, report = self.run_engine(self.prepare("--tasks", self.questions(rows)))
        self.assertEqual(report["status"], "stopped")

    def test_the_scorer_can_be_replaced(self):
        strict = self.root / "never.py"
        strict.write_text('print(\'{"score": 0, "success": false}\')')
        root, report = self.run_engine(self.prepare("--judge", strict))
        self.assertEqual(len(report["start_check"]["failed_tasks"]), 2)
        self.assertEqual(report["selection"]["status"], "none")

    def test_claude_code_can_replace_both_scripted_models(self):
        fake = self.root / "bin/claude"
        fake.parent.mkdir()
        fake.write_text(FAKE_CLI.format(python=sys.executable, example=str(EXAMPLE)))
        fake.chmod(0o755)
        root, report = self.run_engine(self.prepare(
            "--claude", fake, "--max-usd", 5, "--agent-usd", 0.2, "--editor-usd", 0.3,
            "--readable", EXAMPLE / "fake_model.py", "--readable", EXAMPLE / "fake_editor.py"))
        self.assertEqual(report["selection"]["status"], "selected", report.get("error"))
        self.assertGreater(report["spending"]["used_usd"], 0)
        self.assertEqual(report["spending"]["unknown_cost_calls"], 0)
        self.assertEqual(load_json(self.cli("evaluate", "--run", root))["acceptance"]["status"], "passed")

    def test_paid_runs_need_every_limit_and_bad_questions_are_refused(self):
        self.assertIn("--claude needs", self.prepare("--claude", sys.executable, "--max-usd", 5, succeeds=False))
        row = self.sample()[0]
        for message, rows in {
            "missing answer": [{**row, "answer": ""}], "unknown split": [{**row, "split": "test"}],
            "Line 2: repeated id": [row, row],
        }.items():
            with self.subTest(message):
                self.assertIn(message, self.prepare("--tasks", self.questions(rows), succeeds=False))

    def ask(self, replies, limit=0, cost=0, question="q"):
        """Run the Agent alone. The model gives the listed replies in order."""
        harness = self.root / "harness"
        shutil.copytree(EXAMPLE / "project/harness", harness, dirs_exist_ok=True)
        model = self.root / "model.py"
        model.write_text(
            "import json, sys\nprompt = json.load(sys.stdin)['prompt']\n"
            f"replies = {replies!r}\nindex = min(prompt.count('你的回覆：'), len(replies) - 1)\n"
            "if replies[index] is None:\n    sys.exit(3)\n"
            f"print(json.dumps({{'text': replies[index], 'usage': {{'cost_usd': {cost!r}}}}}))\n"
        )
        trace = self.root / "trace.jsonl"
        trace.unlink(missing_ok=True)
        done = subprocess.run(
            [sys.executable, str(EXAMPLE / "agent.py"), str(limit), sys.executable, str(model)],
            input=json.dumps({"instruction": "i", "input": {"question": question},
                              "harness_file": str(harness / "systemprompt.md")}),
            text=True, capture_output=True, check=False,
            env={**os.environ, "AGENT_TUNE_TRACE_PATH": str(trace), "AGENT_TUNE_RUN_ID": "r"})
        events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
        return done.returncode, json.loads(done.stdout), [row for row in events if row["event"] == "tool_result"]

    def test_agent_calculates_and_recovers_from_bad_requests(self):
        code, result, tools = self.ask([
            "not json", '{"tool": "delete", "input": "x"}', '{"tool": "calculate", "input": "1 / 0"}',
            '{"tool": "calculate", "input": "__import__(1)"}', '{"tool": "search", "input": "x"}',
            '```json\n{"tool": "calculate", "input": "(3 + 4) * 2"}\n```', '{"answer": 14}',
        ])
        self.assertEqual((code, result["answer"]), (0, "14"))
        self.assertEqual([row["error"] for row in tools], [True] * 4 + [False] * 2)
        self.assertEqual(tools[-1]["output"], "14")

    def test_agent_stops_at_its_limits_and_reports_unknown_cost(self):
        search = '{"tool": "search", "input": "x"}'
        self.assertEqual(self.ask([search])[1]["usage"]["model_calls"], 8)
        self.assertEqual(self.ask([search], limit=0.2, cost=0.1)[1]["usage"], {"cost_usd": 0.2, "model_calls": 2})
        code, result, _ = self.ask([search, None])
        self.assertEqual((code, result["usage"]["cost_usd"]), (1, None))
        self.assertIsNone(self.ask(['{"answer": "x"}'], cost=None)[1]["usage"]["cost_usd"])

    def test_judge_accepts_equal_answers_only(self):
        for answer, accepted, expected in (
            ("The Eiffel Tower.", "eiffel tower", True), ("1,200", "1200.0", True), ("４５天", ["45天"], True),
            ("A", "A", True), ("B", "A", False), ("", "A", False), ("not Paris", "Paris", False), ("the", "a", False),
        ):
            with self.subTest(answer=answer, accepted=accepted):
                done = subprocess.run([sys.executable, str(EXAMPLE / "judge.py")], check=True, text=True,
                                      capture_output=True, input=json.dumps(
                                          {"output": json.dumps({"answer": answer}), "reference": accepted}))
                self.assertIs(json.loads(done.stdout)["success"], expected)


if __name__ == "__main__":
    unittest.main()
