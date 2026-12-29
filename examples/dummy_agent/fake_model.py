"""Stand in for a model without cost. It answers "A的B的C是什麼？" and needs a rule to search more than once."""

import json
import re
import sys

RULE = "答案還要再查一層時"

request = json.load(sys.stdin)
prompt = request["prompt"]
entity, *steps = re.search(r"問題：(.+?)是什麼？", prompt)[1].split("的")
turns = prompt.count("你的回覆：")
for step in steps[:turns]:
    found = re.search(rf"{re.escape(entity)}的{re.escape(step)}是(.+?)。", prompt)
    entity = found[1] if found else "不知道"
if turns == 0 or turns < len(steps) and RULE in request["system"]:
    action = {"tool": "search", "input": f"{entity}的{steps[turns]}"}
else:
    action = {"answer": entity}
print(json.dumps({"text": json.dumps(action, ensure_ascii=False), "usage": {"cost_usd": 0}}))
