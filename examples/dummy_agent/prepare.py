"""Turn a question file into an experiment for the dummy Agent. Scripted models are the default."""

import argparse
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLAUDE = HERE.parent / "notion_links"
INSTRUCTION = "回答問題。"


def load(path):
    """Split private answers from the tasks."""
    tasks, answers = {"train": [], "validation": [], "holdout": []}, {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        missing = [field for field in ("id", "split", "question", "answer") if row.get(field) in (None, "", [])]
        if missing or row["split"] not in tasks:
            raise SystemExit(f"Line {number}: " + (f"missing {', '.join(missing)}" if missing else "unknown split"))
        if row["id"] in answers:
            raise SystemExit(f"Line {number}: repeated id {row['id']}")
        tasks[row["split"]].append({
            "id": row["id"], "instruction": INSTRUCTION,
            "input": {"question": row["question"], "documents": row.get("documents", [])},
        })
        answers[row["id"]] = row["answer"]
    return tasks, answers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-source", type=Path, required=True, help="Pinned Harness² checkout")
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--tasks", type=Path, default=HERE / "sample.jsonl", help="Questions, one JSON object per line")
    parser.add_argument("--judge", type=Path, default=HERE / "judge.py", help="Scorer script")
    parser.add_argument("--min-additional-correct", type=int, default=1)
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
    tasks, answers = load(args.tasks)

    if args.claude:
        cli = str(args.claude.resolve(strict=True))
        model = [str(HERE / "claude_model.py"), cli, args.model]
        editor = [str(CLAUDE / "editor.py"), cli, args.model, str(args.editor_usd)]
        max_usd, agent_usd, editor_usd = amounts
    else:
        model, editor = [str(HERE / "fake_model.py")], [str(HERE / "fake_editor.py")]
        max_usd = agent_usd = editor_usd = 0
    settings = {
        "engine_source": str(args.engine_source.resolve()), "project": "project", "tasks": "tasks.json",
        "evaluation_references": "answers.json", "output_dir": "runs", "timeout": 600,
        "engine_options": {"k": 1, "mode": "sequential"},
        "agent_command": [sys.executable, str(HERE / "agent.py"), str(agent_usd), sys.executable, *model],
        "editor_command": [sys.executable, *editor],
        "evaluation_command": [sys.executable, str(args.judge.resolve(strict=True))],
        "budget": {"max_usd": max_usd, "estimates_usd": {
            "agent_command": agent_usd, "editor_command": editor_usd, "evaluation_command": 0}},
        "acceptance": {"holdout": {
            "min_additional_correct": args.min_additional_correct, "repeats": args.repeats}},
    }
    if sys.platform == "darwin":  # Read limits need macOS. The SDK warns when they are missing.
        settings["readable_paths"] = [str(CLAUDE), *(str(path.expanduser().resolve()) for path in args.readable)]
    directory = args.directory.resolve()
    directory.mkdir(parents=True)
    shutil.copytree(HERE / "project", directory / "project")
    for name, value in (("tasks.json", tasks), ("answers.json", answers), ("config.json", settings)):
        (directory / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(directory / "config.json")


if __name__ == "__main__":
    main()
