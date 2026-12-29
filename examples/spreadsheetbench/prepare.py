"""Turn the SpreadsheetBench split into an experiment. The scripted model is the default."""

import argparse
import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from container import IMAGE, docker, encode, work

HERE = Path(__file__).resolve().parent
DUMMY = HERE.parent / "dummy_agent"
CLAUDE = HERE.parent / "notion_links"
SPLITS = ("train", "validation", "holdout")
INSTRUCTION = "依題目修改活頁簿。"


def position(row):
    """Name the sheet in every range, because the evaluator otherwise reads the first sheet."""
    sheet = row.get("answer_sheet")
    ranges = row["answer_position"].split(",")
    return ",".join(part if "!" in part or not sheet else f"'{sheet}'!{part.strip()}" for part in ranges)


def only(folder, pattern):
    # Names vary, such as initial.xlsx or a reference named after another ID.
    found = sorted(folder.glob(pattern))
    if len(found) != 1:
        raise SystemExit(f"Expected one {pattern} in {folder}")
    return found[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-source", type=Path, required=True, help="Pinned Harness² checkout")
    parser.add_argument("--dataset", type=Path, required=True, help="Folder printed by download.py")
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--split", type=Path, default=HERE / "split.json")
    parser.add_argument("--min-additional-correct", type=int, default=6)
    parser.add_argument("--repeats", type=int, default=1, help="Runs of each holdout task, an odd number")
    paid = parser.add_argument_group("paid model", "All of --claude, --max-usd, --agent-usd and --editor-usd")
    paid.add_argument("--claude", type=Path, help="Claude Code executable. Leave out to use the scripted model")
    paid.add_argument("--model", default="claude-sonnet-5-6")
    paid.add_argument("--max-usd", type=float, help="Limit of the whole round")
    paid.add_argument("--agent-usd", type=float, help="Limit of one Agent run")
    paid.add_argument("--editor-usd", type=float, help="Limit of one editor call")
    paid.add_argument("--readable", type=Path, action="append", default=[], help="Extra path the CLI needs to read")
    args = parser.parse_args()
    amounts = (args.max_usd, args.agent_usd, args.editor_usd)
    if args.claude and not all(amount and amount > 0 for amount in amounts):
        parser.error("--claude needs --max-usd, --agent-usd and --editor-usd above 0")
    if not args.claude and any(amount is not None for amount in amounts):
        parser.error("cost limits apply to --claude only")

    host = subprocess.run(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
                          capture_output=True, text=True, check=True).stdout.strip()
    found = docker(host, "image", "inspect", "--format", "{{.Id}}", IMAGE)
    if found.returncode:
        raise SystemExit("The container image is missing. Run download.py first")
    image = found.stdout.strip()  # Pin the exact build in the saved configuration.

    dataset = args.dataset.resolve(strict=True)
    rows = {str(row["id"]): row for row in json.loads((dataset / "dataset.json").read_text(encoding="utf-8"))}
    split = json.loads(args.split.read_text(encoding="utf-8"))
    chosen = [(name, str(task_id)) for name in SPLITS for task_id in split[name]]
    ids = [task_id for _, task_id in chosen]
    if len(set(ids)) != len(ids) or set(ids) & set(split.get("excluded", [])) or set(ids) - set(rows):
        raise SystemExit("The split has repeated, excluded or unknown IDs")

    directory = args.directory.resolve()
    directory.mkdir(parents=True)
    inputs, answers, tasks = directory / "inputs", {}, {name: [] for name in SPLITS}
    inputs.mkdir()

    def convert(item):
        name, task_id = item
        row = rows[task_id]
        folder = dataset / row["spreadsheet_path"]
        workbook = inputs / f"{task_id}.xlsx"
        shutil.copy2(only(folder, "*init*.xlsx"), workbook)
        where = position(row)
        reference = {"workbook": str(workbook), "golden": str(only(folder, "*golden.xlsx")),
                     "answer_position": where, "instruction_type": row["instruction_type"]}
        return name, {"id": task_id, "instruction": INSTRUCTION, "input": {
            "question": row["instruction"], "answer_position": where, "workbook": str(workbook),
            "preview": work(host, image, "preview", encode(workbook))["preview"]}}, reference

    with ThreadPoolExecutor(4) as pool:
        for name, task, reference in pool.map(convert, chosen):
            tasks[name].append(task)
            answers[task["id"]] = reference

    if args.claude:
        cli = str(args.claude.resolve(strict=True))
        model = [str(DUMMY / "claude_model.py"), cli, args.model]
        editor = [str(CLAUDE / "editor.py"), cli, args.model, str(args.editor_usd)]
        max_usd, agent_usd, editor_usd = amounts
    else:
        model, editor = [str(HERE / "fake_model.py")], [str(DUMMY / "fake_editor.py")]
        max_usd = agent_usd = editor_usd = 0
    settings = {
        "engine_source": str(args.engine_source.resolve()), "project": "project", "tasks": "tasks.json",
        "evaluation_references": "answers.json", "output_dir": "runs", "timeout": 900,
        "engine_options": {"k": 1, "mode": "sequential"},
        "agent_command": [sys.executable, str(HERE / "agent.py"), host, image, str(agent_usd), sys.executable, *model],
        "editor_command": [sys.executable, *editor],
        "evaluation_command": [sys.executable, str(HERE / "judge.py"), host, image],
        "budget": {"max_usd": max_usd, "estimates_usd": {
            "agent_command": agent_usd, "editor_command": editor_usd, "evaluation_command": 0}},
        "acceptance": {"holdout": {
            "min_additional_correct": args.min_additional_correct, "repeats": args.repeats}},
    }
    if sys.platform == "darwin":  # Read limits need macOS. The SDK warns when they are missing.
        settings["readable_paths"] = [str(HERE), str(DUMMY), str(CLAUDE), str(inputs),
                                      *(str(path.expanduser().resolve()) for path in args.readable)]
    shutil.copytree(HERE / "project", directory / "project")
    for name, value in (("tasks.json", tasks), ("answers.json", answers), ("config.json", settings)):
        (directory / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(directory / "config.json")


if __name__ == "__main__":
    main()
