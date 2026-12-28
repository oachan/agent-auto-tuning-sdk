"""Write an SDK configuration beside a new experiment's output directory."""

import json
import sys
from pathlib import Path

if len(sys.argv) != 3:
    raise SystemExit("Usage: python prepare.py WIKISKILL_CHECKOUT NEW_DIRECTORY")

source = Path(__file__).resolve().parent
directory = Path(sys.argv[2]).resolve()
directory.mkdir(parents=True, exist_ok=False)
settings = {
    "engine_source": str(Path(sys.argv[1]).resolve(strict=True)),
    "project": str(source / "project"),
    "tasks": str(source / "tasks.json"),
    "output_dir": "runs",
    "evaluation_references": str(source / "refs.json"),
    "evaluation_version": "poll-v1",
}
for name, script in {
    "agent_command": "agent.py",
    "editor_command": "edit.py",
    "selection_command": "select_poll.py",
    "evaluation_command": "judge.py",
}.items():
    settings[name] = [sys.executable, str(source / script)]

config = directory / "config.json"
config.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
print(config)
