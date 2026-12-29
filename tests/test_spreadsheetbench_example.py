"""Check the SpreadsheetBench example with a synthetic workbook and scripted models, without the dataset."""

import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/spreadsheetbench"
sys.path.insert(0, str(EXAMPLE))
import container  # noqa: E402
import prepare  # noqa: E402
import screen  # noqa: E402

START = "import openpyxl\nbook = openpyxl.Workbook()\nsheet = book.active\nsheet.append([1, None])\nsheet.append([2, None])\n"
SAVE = "book.save('output.xlsx')\n"
OPEN = "import openpyxl\nbook = openpyxl.load_workbook('init.xlsx')\nsheet = book.active\n"
FORMULA = OPEN + "sheet['B1'], sheet['B2'] = '=A1*10', '=A2*10'\n" + SAVE
# Stands in for the Claude Code CLI, with a price that reaches the cap.
FAKE_CLI = '''#!{python}
import json
print(json.dumps({{"type": "result", "is_error": False, "result": {reply!r}, "total_cost_usd": 0.5}}))
'''


class PureTest(unittest.TestCase):
    def test_every_range_names_its_sheet_when_the_dataset_gives_one(self):
        for row, expected in (
            ({"answer_position": "A1:B2,C3", "answer_sheet": "My Sheet"}, "'My Sheet'!A1:B2,'My Sheet'!C3"),
            ({"answer_position": "'Q'!A1", "answer_sheet": "Q"}, "'Q'!A1"),
            ({"answer_position": "G3:G6"}, "G3:G6"),
        ):
            with self.subTest(expected):
                self.assertEqual(prepare.position(row), expected)

    def test_code_is_taken_from_the_last_block(self):
        done = subprocess.run(
            [sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); from agent import extract\n"
             "print([extract('x\\n```python\\na\\n```\\n```py\\nb\\n```'), extract(' c ')])", str(EXAMPLE)],
            capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.strip(), "['b', 'c']")

    def test_the_start_condition_needs_a_verdict_for_every_task(self):
        def cases(*verdicts):
            return [{"task_id": str(index), "status": "x", "success": value} for index, value in enumerate(verdicts)]
        self.assertTrue(screen.summarize(cases(*[False] * 3, *[True] * 7), 10, 0.3)["meets_start_condition"])
        self.assertFalse(screen.summarize(cases(*[False] * 2, *[True] * 8), 10, 0.3)["meets_start_condition"])
        open_result = screen.summarize(cases(*[False] * 5, None), 6, 0.3)
        self.assertIsNone(open_result["meets_start_condition"])
        self.assertEqual((open_result["judged"], open_result["failure_rate"]), (5, 1))

    def test_split_has_no_overlap(self):
        split = json.loads((EXAMPLE / "split.json").read_text())
        ids = [item for name in ("train", "validation", "holdout", "excluded") for item in split[name]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual([len(split[name]) for name in prepare.SPLITS], [3, 20, 40])


@unittest.skipUnless(os.environ.get("AGENT_TUNE_TEST_SPREADSHEET"), "Run download.py, then set AGENT_TUNE_TEST_SPREADSHEET=1")
class ContainerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.host = subprocess.run(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
                                  capture_output=True, text=True, check=True).stdout.strip()
        cls.init = cls.run_code(START + SAVE, "")["workbook"]
        cls.golden = cls.run_code(START + "sheet['B1'], sheet['B2'] = 10, 20\n" + SAVE, "")["workbook"]

    @classmethod
    def run_code(cls, code, workbook=None, **fields):
        return container.work(cls.host, container.IMAGE, "run", cls.init if workbook is None else workbook,
                              code=code, **fields)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def judge(self, code):
        paths = {}
        for name in ("init", "golden"):
            paths[name] = self.root / f"{name}.xlsx"
            paths[name].write_bytes(base64.b64decode(getattr(self, name)))
        done = subprocess.run(
            [sys.executable, str(EXAMPLE / "judge.py"), self.host, container.IMAGE], capture_output=True, text=True,
            check=True, input=json.dumps({"output": json.dumps({"answer": code}), "reference": {
                "workbook": str(paths["init"]), "golden": str(paths["golden"]),
                "instruction_type": "Cell-Level Manipulation", "answer_position": "B1:B2"}}))
        return json.loads(done.stdout)

    def test_scorer_recalculates_formulas_and_needs_every_cell(self):
        self.assertTrue(self.judge(FORMULA)["success"])
        self.assertFalse(self.judge(OPEN + "sheet['B1'] = 10\n" + SAVE)["success"])
        for code, feedback in (("1 / 0", "ZeroDivisionError"), ("pass", "output.xlsx"),
                               ("open('output.xlsx', 'w').write('x')", "unreadable")):
            with self.subTest(code):
                result = self.judge(code)
                self.assertIs(result["success"], False)
                self.assertIn(feedback, result["feedback"])

    def test_code_has_no_network_host_files_or_keys_and_is_stopped(self):
        os.environ["SPREADSHEET_TEST_KEY"] = "secret"
        self.addCleanup(os.environ.pop, "SPREADSHEET_TEST_KEY")
        for code, error in (
            ("import urllib.request; urllib.request.urlopen('https://1.1.1.1', timeout=3)", "URLError"),
            (f"open({str(EXAMPLE / 'split.json')!r})", "FileNotFoundError"),
            ("import os; os.environ['SPREADSHEET_TEST_KEY']", "KeyError"),
            ("open('/opt/runner.py', 'a')", "Permission denied"),
        ):
            with self.subTest(error):
                self.assertIn(error, self.run_code(code)["error"])
        self.assertIn("已停止", self.run_code("while True: pass", timeout=2)["error"])

    def prepare(self, tasks, *args):
        engine = os.environ.get("AGENT_TUNE_TEST_HARNESS2")
        if not engine:
            self.skipTest("Set AGENT_TUNE_TEST_HARNESS2 to the pinned checkout")
        rows, dataset = [], self.root / "dataset"
        for number in range(tasks + 2):
            folder = dataset / f"spreadsheet/{number}"
            folder.mkdir(parents=True)
            init, golden = ("initial.xlsx", "golden.xlsx") if number == 0 else ("1_x_init.xlsx", "1_x_golden.xlsx")
            (folder / init).write_bytes(base64.b64decode(self.init))
            (folder / golden).write_bytes(base64.b64decode(self.golden))
            rows.append({"id": number, "instruction": "Multiply column A by ten", "answer_position": "B1:B2",
                         "instruction_type": "Cell-Level Manipulation", "spreadsheet_path": f"spreadsheet/{number}"})
        (dataset / "dataset.json").write_text(json.dumps(rows))
        split = self.root / "split.json"
        ids = [str(row["id"]) for row in rows]
        split.write_text(json.dumps({"train": ids[:1], "holdout": ids[1:2], "validation": ids[2:]}))
        done = subprocess.run([sys.executable, str(EXAMPLE / "prepare.py"), "--engine-source", engine, "--dataset",
                               str(dataset), "--split", str(split), "--directory", str(self.root / "trial"),
                               "--min-additional-correct", "1", *map(str, args)],
                              capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("golden", (self.root / "trial/tasks.json").read_text())
        return done.stdout.strip()

    def screen(self, config, code):
        done = subprocess.run([sys.executable, str(EXAMPLE / "screen.py"), "--config", config, "--workers", "1"],
                              capture_output=True, text=True, check=False, env={**os.environ, "PYTHONPATH": str(ROOT)})
        self.assertEqual(done.returncode, code, done.stderr)
        return json.loads(done.stdout)

    def fake_cli(self, code):
        path = self.root / "bin/claude"
        path.parent.mkdir()
        path.write_text(FAKE_CLI.format(python=sys.executable, reply=f"```python\n{code}```"))
        path.chmod(0o755)
        return path

    def test_screening_reports_the_failure_rate_of_the_scripted_model(self):
        result = self.screen(self.prepare(2), 0)
        self.assertEqual((result["wrong"], result["failure_rate"], result["meets_start_condition"]), (2, 1, True))

    def test_screening_stops_at_the_cap_without_a_conclusion(self):
        config = self.prepare(3, "--claude", self.fake_cli(FORMULA), "--max-usd", 1, "--agent-usd", 0.5,
                              "--editor-usd", 0.5)
        result = self.screen(config, 1)
        self.assertEqual((result["judged"], result["wrong"], result["spending"]["used_usd"]), (2, 0, 1))
        self.assertIsNone(result["meets_start_condition"])
        self.assertEqual([row["status"] for row in result["without_verdict"]], ["budget_stop"])


if __name__ == "__main__":
    unittest.main()
