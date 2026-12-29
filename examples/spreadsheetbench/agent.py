"""Answer one spreadsheet task with a single model call. The model writes Python and gets no tools.

Usage: agent.py DOCKER_HOST IMAGE MAX_USD MODEL_COMMAND...
The model command follows the same contract as in the dummy Agent.
"""

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

from container import encode, work

spec = importlib.util.spec_from_file_location("dummy_agent", Path(__file__).parents[1] / "dummy_agent/agent.py")
dummy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dummy)

# The task format stays here, so tuning cannot break it. Only the Harness text may change.
PROTOCOL = """回覆格式：只回覆一個 ```python 程式碼區塊，內容是完整的 Python 程式。
- 程式從目前目錄讀取 `init.xlsx`，將修改後的整份活頁簿存成 `output.xlsx`。
- 可以使用 openpyxl 與 pandas，沒有網路。程式只執行一次，不會有修改的機會。
- 答案位置沒有寫工作表名稱時，指第一個工作表。"""


def extract(text):
    """Take the last code block, or the whole reply when it has none."""
    blocks = re.findall(r"```(?:python|py)?[ \t]*\n(.*?)```", text, re.DOTALL)
    return (blocks[-1] if blocks else text).strip()


def main():
    host, image, limit, command = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4:]
    task = json.load(sys.stdin)
    given = task["input"]
    trace = dummy.Trace()
    system = dummy.load_harness(Path(task["harness_file"]), trace, PROTOCOL)
    prompt = (f"{task['instruction']}\n\n題目：\n{given['question']}\n\n答案位置：{given['answer_position']}\n\n"
              f"活頁簿各工作表的前 5 列：\n{given['preview']}\n")
    done = subprocess.run(command, input=json.dumps({"system": system, "prompt": prompt, "max_usd": limit}),
                          text=True, capture_output=True, check=False)
    try:
        reply = json.loads(done.stdout)
        text, cost = reply["text"], (reply.get("usage") or {}).get("cost_usd")
    except (ValueError, KeyError, TypeError):
        text, cost = None, None
    usage = {"cost_usd": cost, "model_calls": 1}
    if text is None or done.returncode:
        print(json.dumps({"answer": "", "usage": usage}))
        raise SystemExit(f"The model command failed (exit {done.returncode}): {done.stderr[-2000:]}")
    code = extract(text)
    trace.add("model_reply", text=text[:6000])
    error = None
    try:
        # Run it here too, so the Trace shows errors that the editor can learn from.
        error = work(host, image, "run", encode(given["workbook"]), code=code)["error"]
    except (RuntimeError, OSError, ValueError) as exc:
        print(json.dumps({"answer": code, "usage": usage}, ensure_ascii=False))
        raise SystemExit(str(exc))
    trace.add("code_result", error=bool(error), output=error or "已產生 output.xlsx")
    print(json.dumps({"answer": code, "error": error, "usage": usage}, ensure_ascii=False))


if __name__ == "__main__":
    main()
