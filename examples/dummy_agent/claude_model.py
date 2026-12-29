"""Answer one Agent step with Claude Code, without giving it any tools. This uses a paid model.

Usage: claude_model.py CLAUDE_EXECUTABLE MODEL
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "notion_links"))
from claude_cli import finish, session

cli, model = sys.argv[1:3]
request = json.load(sys.stdin)
result, usage, _ = session(cli, model, request["max_usd"], request["prompt"], request["system"], tools="")
finish({"text": result.get("result") or ""}, usage, result)
