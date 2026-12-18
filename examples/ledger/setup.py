"""Generate a local SDK config without embedding machine-specific paths in Git."""

import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--editor-variant", choices=("candidate", "tie"), default="candidate")
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    command = [sys.executable, str(here / "command.py")]
    folder = args.output.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    config = {
        "engine_source": str(args.engine_source.resolve()),
        "project": str(here / "project"),
        "tasks": str(here / "tasks.json"),
        "output_dir": str(folder / "runs"),
        "agent_command": [*command, "agent"],
        "editor_command": [*command, "editor", args.editor_variant],
        "selection_command": [*command, "score"],
        "evaluation_command": [*command, "score"],
        "evaluation_version": "ledger-fixture-v1",
        "engine_options": {},
    }
    path = folder / "config.json"
    with path.open("x", encoding="utf-8") as handle:
        json.dump(config, handle, ensure_ascii=False, indent=2)
    print(path)


if __name__ == "__main__":
    main()
