"""Convert one exported Notion page with a real model, using the supplied Harness."""

import json
import sys
from pathlib import Path

from claude_cli import finish, session, write_trace

ALWAYS_ON = ("systemprompt.md", "guardrails.md", "LongTermMEMORY.md", "tool_descriptions/tool_guidance.md")


def main():
    cli, model, budget = sys.argv[1:4]
    task = json.load(sys.stdin)
    harness = Path(task["harness_file"]).parent
    loaded = [path for path in ALWAYS_ON if (harness / path).is_file() and (harness / path).read_text().strip()]
    system = "\n\n".join((harness / path).read_text(encoding="utf-8").strip() for path in loaded)
    components = sorted([*harness.glob("skills/*/SKILL.md"), *harness.glob("sub_agents/*/AGENT.md")])
    if components:
        system += "\n\n可用的 Skill，適用時先讀取：\n" + "\n".join(f"- {path.as_posix()}" for path in components)
    page = Path("page.md")
    page.write_text(task["input"]["page"], encoding="utf-8")
    prompt = f"{task['instruction']}\n\n檔案位置：page.md\n發布路徑：{task['input']['path']}"
    result, usage, events = session(cli, model, budget, prompt, system)
    write_trace(events, harness, loaded)
    finish({"page": page.read_text(encoding="utf-8")}, usage, result)


main()
