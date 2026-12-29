"""Stand in for the Harness² editor without cost. It always proposes the same tool guidance."""

import json
import sys
from pathlib import Path

RULE = "答案還要再查一層時，用查到的名稱再次 `search`，直到找到問題要的內容。"

label = json.load(sys.stdin)["label"]
if label.startswith("experience."):
    text = (
        "<edits>\ncomponent: tool_descriptions/tool_guidance.md\ncandidates: inv1\n"
        "change: search again with the name that was found\nobserved: the probe searched for each step\n"
        "verdict: helped\n</edits>\n<experience>\ncue: The first result only names another entry\n"
        f"lesson: {RULE}\nevidence: The probe trajectory shows the second search.\nconfidence: high\n</experience>"
    )
elif label.startswith("select."):
    text = f"<why>Use the first candidate.</why>\n```choice\n{sorted(Path('candidates').glob('*.md'))[0].stem}\n```"
else:
    guidance = Path("harness/tool_descriptions/tool_guidance.md")
    guidance.write_text(guidance.read_text(encoding="utf-8").rstrip() + f"\n- {RULE}\n", encoding="utf-8")
    text = "<notes>Search again when the first result is not the final answer.</notes>"
print(json.dumps({"text": text, "usage": {"cost_usd": 0}}, ensure_ascii=False))
