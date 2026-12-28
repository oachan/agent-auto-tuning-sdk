"""Answer one Harness² editing or reflection request with a real model."""

import json
import sys

from claude_cli import finish, session

SYSTEM = (
    "你負責改進另一個 Agent 的指令檔。依任務說明檢查證據，再修改允許的檔案。"
    "目前的工作目錄就是任務說明中的 context/ 目錄，因此 context/harness/ 對應到 ./harness/。"
    "修改要能適用於同類的其他頁面，不要寫入只適用這一頁的答案。"
)


def main():
    cli, model, budget = sys.argv[1:4]
    request = json.load(sys.stdin)
    if request["role"] != "harness2":
        raise SystemExit("This editor supports Harness² only")
    result, usage, _ = session(cli, model, budget, request["mission"], SYSTEM)
    finish({"text": result.get("result") or ""}, usage, result)


main()
