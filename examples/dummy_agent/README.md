# Dummy agent｜驗證調校流程的問答範例

一個小型問答 Agent，用來當 Harness² 的調校對象。預設使用假模型與假 editor，不呼叫付費模型。假模型只驗證流程，不代表調校成效。

```sh
config=$(python3.12 examples/dummy_agent/prepare.py --engine-source /path/to/harness2 --directory ./dummy-run)
run=$(agent-tune run --engine harness2 --config "$config")
agent-tune diff --run "$run"
agent-tune evaluate --run "$run" --summary
```

自製題目共 8 題。原版只查一次就回答，遇到要接著查的題目會答錯。候選在工具說明加上「再查一次」的規則，保留集多答對 3 題並通過驗收。

## 可以調校的內容

- `project/harness/systemprompt.md`：指令。
- `project/harness/tool_descriptions/tool_guidance.md`：`search` 與 `calculate` 的使用說明。

工具程式、回覆格式與 8 步上限寫在 `agent.py`，不開放調校。editor 新增的其他 Harness 文字檔也會載入。

## 換題目與評分

用 `--tasks` 指定 JSONL 檔，每行一題：

```json
{"id": "q1", "split": "train", "question": "問題", "documents": [{"title": "選填", "text": "內容"}], "answer": "答案"}
```

- `split` 為 `train`、`validation` 或 `holdout`。`documents` 選填，沒有文件的題目可省略。
- `answer` 可以是一個答案，或多個可接受答案的陣列。答案只交給評分器，不會出現在 Agent 收到的題目中。
- `judge.py` 忽略大小寫、全半形、前後標點與英文冠詞，數字比較數值。需要其他評分方式時，用 `--judge` 指定腳本。它從 stdin 收到 `task`、`output` 與 `reference`，回傳 `score` 與 `success`。
- `--min-additional-correct` 與 `--repeats` 設定保留集的驗收門檻，預設都是 1，只適合驗證流程。

假模型只看得懂「A的B的C是什麼？」這種問法。換成其他題目時，要一併換成真實模型。

## 換模型

**以下會使用付費模型。** 目前只用假的 Claude Code 測過，還沒有用真實模型跑過。

```sh
cli=$(readlink -f "$(command -v claude)")
python3.12 examples/dummy_agent/prepare.py --engine-source /path/to/harness2 --directory ./paid-run \
  --tasks questions.jsonl --claude "$cli" --max-usd 5 --agent-usd 0.2 --editor-usd 0.3 \
  --readable "$(dirname "$(dirname "$cli")")" --readable ~/.claude.json --readable ~/Library/Keychains
```

金額只是範例。`--agent-usd` 是一題的上限，由各步驟共用。Claude Code 在每個回合後才檢查限額，因此可能略微超出。

模型是獨立的命令。要接其他模型時，改寫設定檔 `agent_command` 中 `agent.py` 與金額之後的部分。命令從 stdin 讀取 `system`、`prompt`、`max_usd`，回傳 `{"text": "...", "usage": {"cost_usd": 0.01}}`。
