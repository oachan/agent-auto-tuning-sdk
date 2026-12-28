"""Run the real-model example end to end with a scripted stand-in for Claude Code."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_auto_tuning.runtime.commands import load_json

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/notion_links"
IDS = {"docs/a/one.md": "1" * 32, "docs/b/two.md": "2" * 32, "docs/a/three.md": "3" * 32, "docs/a/main.md": "4" * 32}
PAGE = f"""> Source: https://app.notion.com/p/{IDS['docs/a/main.md']}

[one](one.md) [two](../b/two.md) [three](three.md) [web](https://example.com)
"""
# Stands in for the CLI: converts links only once the Harness tells it to.
FAKE = '''#!{python}
import json, re, sys
from pathlib import Path
prompt = sys.stdin.read()
system = sys.argv[sys.argv.index("--system-prompt") + 1]
text = "<notes>Name the link rule.</notes>"
if Path("page.md").is_file():
    text = "done"
    if "RELATIVE" in system:
        page = Path("page.md").read_text()
        for number, target in (("1", "one.md"), ("2", "../b/two.md"), ("3", "three.md")):
            page = page.replace("(https://app.notion.com/p/" + number * 32 + ")", "(" + target + ")")
        Path("page.md").write_text(page)
elif "<experience>" in prompt:
    text = "<experience>\\ncue: links\\nlesson: RELATIVE\\nevidence: trace\\nconfidence: high\\n</experience>"
else:
    file = Path("harness/systemprompt.md")
    file.write_text(file.read_text() + "RELATIVE\\n")
print(json.dumps({{"type": "assistant", "message": {{"content": [{{"type": "text", "text": text}}]}}}}))
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "result": text,
                  "total_cost_usd": 0.05, "num_turns": 2, "usage": {{"input_tokens": 10, "output_tokens": 5}}}}))
'''


class NotionExampleTest(unittest.TestCase):
    def test_trial_measures_cost_and_the_judge_sees_the_improvement(self):
        engine = os.environ.get("AGENT_TUNE_TEST_HARNESS2")
        if not engine or sys.platform != "darwin":
            self.skipTest("Needs macOS and AGENT_TUNE_TEST_HARNESS2")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        repo = root / "repo"
        for path in IDS:
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(PAGE if path.endswith("main.md") else "# Other\n")
        (repo / ".notion-mirror-map.json").write_text(json.dumps(
            {"entries": {page: {"title": path, "path": path} for path, page in IDS.items()}}))
        fake = root / "bin/claude"
        fake.parent.mkdir()
        fake.write_text(FAKE.format(python=sys.executable))
        fake.chmod(0o755)

        config = subprocess.run([
            sys.executable, str(EXAMPLE / "prepare.py"), "--repo", str(repo), "--engine-source", engine,
            "--directory", str(root / "trial"), "--page", "docs/a/main.md", "--claude", str(fake),
            "--readable", str(fake.parent), "--max-usd", "1.2", "--agent-usd", "0.12", "--editor-usd", "0.25",
        ], check=True, capture_output=True, text=True).stdout.strip()
        done = subprocess.run([sys.executable, "-m", "agent_auto_tuning.cli", "run", "--engine", "harness2",
                               "--config", config], cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        run = Path(done.stdout.strip())
        report = load_json(run / "report.json")
        self.assertEqual(report["spending"]["calls"], 8)
        self.assertAlmostEqual(report["spending"]["used_usd"], 0.4)

        task = load_json(root / "trial/tasks.json")["train"][0]
        self.assertEqual(task["input"]["page"].count("https://app.notion.com/p/"), 4)
        expected = load_json(root / "trial/expected.json")["page-1"]
        verdicts = {}
        for path in run.glob("native/executions/**/command/stdout"):
            verdict = subprocess.run(
                [sys.executable, str(EXAMPLE / "judge.py")], check=True, capture_output=True, text=True,
                input=json.dumps({"task": task, "output": path.read_text(), "reference": expected}),
            )
            verdicts[path.parents[1].name] = json.loads(verdict.stdout)
        self.assertEqual({name: row["success"] for name, row in verdicts.items()},
                         {"base1": False, "inv1": True, "dom1": True, "c1": True})
        self.assertEqual(verdicts["base1"]["quality"]["missed"], 3)


if __name__ == "__main__":
    unittest.main()
