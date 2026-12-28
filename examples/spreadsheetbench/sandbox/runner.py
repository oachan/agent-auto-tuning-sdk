"""Run one workbook operation inside the container. JSON on stdin, JSON on stdout, no mounted files."""

import base64
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import openpyxl

PREVIEW_ROWS, PREVIEW_COLUMNS, PREVIEW_CELL = 5, 60, 100


def preview(work, data):
    """Show the first rows of every sheet, with cell names so positions stay clear."""
    book = openpyxl.load_workbook(work / "init.xlsx")
    parts = []
    for sheet in book.worksheets:
        lines = [f"工作表 {sheet.title!r}，範圍 {sheet.dimensions}"]
        for row in sheet.iter_rows(max_row=PREVIEW_ROWS, max_col=min(sheet.max_column, PREVIEW_COLUMNS)):
            cells = [f"{cell.coordinate}={str(cell.value)[:PREVIEW_CELL]!r}" for cell in row if cell.value is not None]
            lines.append(" | ".join(cells) or f"（第 {row[0].row} 列空白）")
        if sheet.max_column > PREVIEW_COLUMNS:
            lines.append(f"（只顯示前 {PREVIEW_COLUMNS} 欄）")
        parts.append("\n".join(lines))
    return {"preview": "\n\n".join(parts)}


def run(work, data):
    """Apply model-written code. Its errors are results, not failures of this program."""
    (work / "code.py").write_text(data["code"], encoding="utf-8")
    try:
        done = subprocess.run([sys.executable, "code.py"], cwd=work, capture_output=True, text=True,
                              errors="replace", timeout=data["timeout"], check=False)
    except subprocess.TimeoutExpired:
        return {"error": f"程式超過 {data['timeout']} 秒，已停止", "workbook": None}
    output = work / "output.xlsx"
    if done.returncode:
        return {"error": done.stderr[-2000:] or f"程式結束代碼 {done.returncode}", "workbook": None}
    if output.is_symlink() or not output.is_file():
        return {"error": "程式沒有產生 output.xlsx", "workbook": None}
    return {"error": None, "workbook": base64.b64encode(output.read_bytes()).decode()}


def recalculate(work, source):
    """Let LibreOffice compute formulas, because openpyxl saves them without values."""
    folder = work / "recalculated"
    subprocess.run(["soffice", f"-env:UserInstallation=file://{work}/profile", "--headless", "--convert-to", "xlsx",
                    "--outdir", str(folder), str(source)], capture_output=True, timeout=120, check=False)
    return folder / source.name


def score(work, data):
    """Compare with the official evaluator. The verdict covers every cell in answer_position."""
    spec = importlib.util.spec_from_file_location("evaluation", "/opt/evaluation.py")
    official = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(official)
    golden = work / "golden.xlsx"
    golden.write_bytes(base64.b64decode(data["golden"]))
    openpyxl.load_workbook(golden)  # A broken reference is a scorer error, not a wrong answer.
    try:
        openpyxl.load_workbook(work / "init.xlsx")
    except Exception as exc:
        return {"correct": False, "reason": f"unreadable output: {exc}"}
    result = recalculate(work, work / "init.xlsx")
    if not result.is_file():
        raise RuntimeError("LibreOffice did not produce a workbook")
    correct, _ = official.compare_workbooks(str(golden), str(result), data["instruction_type"], data["answer_position"])
    return {"correct": bool(correct), "reason": None if correct else "cells differ"}


def main():
    data = json.load(sys.stdin)
    os.environ["HOME"] = "/tmp"
    # Printing by a library must not mix with the JSON answer.
    answer, sys.stdout = sys.stdout, sys.stderr
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        work = Path(folder)
        (work / "init.xlsx").write_bytes(base64.b64decode(data["workbook"]))
        result = {"preview": preview, "run": run, "score": score}[data["operation"]](work, data)
    print(json.dumps(result, ensure_ascii=False), file=answer)


if __name__ == "__main__":
    main()
