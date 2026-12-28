"""Initialize a runnable starter project."""

import shutil
import sys
from pathlib import Path

from .runtime.commands import write_json

EXAMPLE = Path(__file__).with_name("ledger_example")


def init_example(directory, engine_source, variant="candidate"):
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    config = directory / "config.json"
    example = directory / "ledger"
    if config.exists() or example.exists():
        raise FileExistsError("An SDK config or ledger example already exists here")
    shutil.copytree(EXAMPLE, example, ignore=shutil.ignore_patterns("__pycache__"))
    command = [sys.executable, str(example / "command.py")]
    write_json(config, {
        "engine_source": str(engine_source.resolve()),
        "project": "ledger/project",
        "tasks": "ledger/tasks.json",
        "output_dir": "runs",
        "agent_command": [*command, "agent"],
        "editor_command": [*command, "editor", variant],
        "selection_command": [*command, "score"],
        "evaluation_references": "ledger/evaluation-references.json",
        "budget": {"max_usd": 0, "estimates_usd": {
            "agent_command": 0, "editor_command": 0, "selection_command": 0,
        }},
        "acceptance": {"holdout": {"min_additional_correct": 1, "repeats": 1}},
    })
    return config
