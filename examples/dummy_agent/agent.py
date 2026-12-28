"""A small question-answering Agent. The model is a command, so a scripted one and a real one are interchangeable.

Usage: agent.py MAX_USD MODEL_COMMAND...
The model command reads {"system", "prompt", "max_usd"} and prints {"text", "usage": {"cost_usd"}}.
"""

import ast
import hashlib
import json
import math
import operator
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

MAX_STEPS = 8
# The reply format stays here, so tuning cannot break it. Only the Harness text may change.
PROTOCOL = """每次只回覆一個 JSON 物件，不加其他文字：
- 使用工具：{"tool": "search", "input": "查詢文字"} 或 {"tool": "calculate", "input": "(3 + 4) * 2"}
- 回答問題：{"answer": "答案"}"""
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def words(text):
    return re.findall(r"[a-z0-9]+|[\u3040-\u30ff\u4e00-\u9fff]", text.lower())


def search(documents, query, limit=3):
    """Rank documents by shared words, counting rare words more."""
    texts = [f"{row.get('title', '')}\n{row['text']}".strip() for row in documents]
    bags = [set(words(text)) for text in texts]
    seen = Counter(word for bag in bags for word in bag)
    wanted = set(words(query))
    scores = [sum(math.log(1 + len(bags) / seen[word]) for word in wanted & bag) for bag in bags]
    ranked = sorted((index for index, score in enumerate(scores) if score), key=lambda index: -scores[index])
    return "\n---\n".join(texts[index] for index in ranked[:limit]) or "找不到相關內容。"


def calculate(expression):
    def value(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -value(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            return OPERATORS[type(node.op)](value(node.left), value(node.right))
        raise ValueError("only numbers, + - * / and parentheses are supported")
    return str(value(ast.parse(expression.strip(), mode="eval").body))


def use_tool(action, documents):
    """Return (output, failed). A bad request is shown to the model instead of ending the run."""
    try:
        if not isinstance(action.get("input"), str):
            raise ValueError("input must be text")
        if action["tool"] == "search":
            return search(documents, action["input"]), False
        if action["tool"] == "calculate":
            return calculate(action["input"]), False
        raise ValueError(f"unknown tool {action['tool']}")
    except (ValueError, SyntaxError, ArithmeticError, RecursionError) as exc:
        return f"錯誤：{exc}", True


def parse(text):
    """Accept a bare JSON object, also inside a code fence."""
    try:
        action = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip()))
    except ValueError:
        return None
    return action if isinstance(action, dict) and ("answer" in action or "tool" in action) else None


class Trace:
    def __init__(self):
        self.path = Path(os.environ["AGENT_TUNE_TRACE_PATH"])
        self.count = 0

    def add(self, event, **fields):
        row = {"event": event, "run_id": os.environ["AGENT_TUNE_RUN_ID"], "step_id": f"s{self.count}", **fields}
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.count += 1


def load_harness(entry, trace, protocol=PROTOCOL):
    """Join every Harness text file into the system prompt and record its exact version."""
    root = entry.parent
    parts = []
    for path in [entry, *sorted(path for path in root.rglob("*.md") if path != entry)]:
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if path == entry:
            trace.add("harness_loaded", sha256=digest)
        else:
            trace.add("harness_file_loaded", path=path.relative_to(root).as_posix(), sha256=digest)
        parts.append(raw.decode("utf-8").strip())
    return "\n\n".join([*filter(None, parts), protocol])


def main():
    limit, command = float(sys.argv[1]), sys.argv[2:]
    task = json.load(sys.stdin)
    documents = task["input"].get("documents", [])
    trace = Trace()
    system = load_harness(Path(task["harness_file"]), trace)
    prompt = f"{task['instruction']}\n\n問題：{task['input']['question']}\n"
    answer, costs, failed = "", [], False
    for _ in range(MAX_STEPS):
        spent = sum(cost or 0 for cost in costs)
        if limit and spent >= limit:
            break
        request = {"system": system, "prompt": prompt, "max_usd": limit - spent}
        done = subprocess.run(command, input=json.dumps(request), text=True, capture_output=True, check=False)
        try:
            reply = json.loads(done.stdout)
            text = reply["text"]
            costs.append((reply.get("usage") or {}).get("cost_usd"))
        except (ValueError, KeyError, TypeError):
            costs.append(None)
            failed = True
        if failed or done.returncode:
            failed = True
            print(f"The model command failed (exit {done.returncode}): {done.stderr[-2000:]}", file=sys.stderr)
            break
        action = parse(text)
        trace.add("model_reply", text=text[:1500])
        if action and "answer" in action:
            answer = str(action["answer"])
            break
        output, error = use_tool(action, documents) if action else ("錯誤：回覆不是指定的 JSON 格式", True)
        trace.add("tool_result", error=error, output=output[:1500])
        prompt += f"\n你的回覆：{text}\n結果：{output}\n"
    # A missing amount stays unknown, so the SDK can stop instead of counting it as free.
    usage = {"cost_usd": None if None in costs else sum(costs), "model_calls": len(costs)}
    print(json.dumps({"answer": answer, "usage": usage}, ensure_ascii=False))
    raise SystemExit(int(failed))


if __name__ == "__main__":
    main()
