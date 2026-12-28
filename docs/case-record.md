# 案例紀錄格式

一筆案例保存 Agent 的一次真實執行，包含當時的條件、結果與判定理由。案例用來挑選調校題目，不會自動變成任務，也不會傳給引擎或 editor。

## 流程

```sh
agent-tune case add draft.json --store /path/to/cases
agent-tune case review <id> --store /path/to/cases --decision confirmed --reviewer <名稱> --redacted
agent-tune case list --store /path/to/cases
```

1. **`add`**　檢查草稿，將檔案複製到案例目錄並記下雜湊。沒填的欄位列入 `unknown`，不推測內容。
2. **`review`**　由人確認或退回。確認前須移除敏感內容並加上 `--redacted`。SDK 不會偵測敏感內容。結果未知的案例不能確認。
3. **`list`**　列出每筆案例還缺什麼，並依任務類型統計。

案例含有真實輸入與輸出，請存放在 Git 以外的目錄。`add` 會原樣複製檔案，因此敏感內容最好在 `add` 前就移除。確認後若修改 `case.json`，原本的確認會失效，須重新 `review`。已複製的檔案若被修改，`list` 會報錯，須刪除該案例後重新加入。

## 草稿

```json
{
  "id": "convert-001",
  "task_type": "page-conversion",
  "sampling": "failure",
  "instruction": "將頁面轉成 Markdown。",
  "input": {"page": "page.json"},
  "input_files": "./input",
  "harness": "./harness",
  "model": "<模型版本>",
  "tools": ["read_page"],
  "environment": "<執行環境版本>",
  "run_id": "run-001",
  "trace": {"project_id": "demo", "trace_id": "trace-001", "snapshot_id": "snapshot-001"},
  "output": "# 標題",
  "output_files": "./output",
  "verdict": {
    "outcome": "failed",
    "cause": "instructions",
    "reason": "遺漏巢狀清單",
    "criteria_version": "v1",
    "judge": "<判定者>"
  }
}
```

| 欄位 | 說明 |
| --- | --- |
| `id`、`task_type` | 必填，使用英文字母、數字、`-` 與 `_` |
| `sampling` | 必填。`failure` 是因為失敗而收集，`random` 是從日常執行隨機抽出，成功的也要收 |
| `verdict` | 必填。`outcome` 為 `passed`、`failed` 或 `unknown`，並附理由、判定標準版本與判定者 |
| `verdict.cause` | 失敗時必填。`instructions`、`tool_guidance`、`model`、`tool`、`environment` 或 `unknown` |
| `harness`、`input_files`、`output_files` | 檔案或目錄，相對於草稿的位置。不接受符號連結 |
| `trace` | Trace Normalization SDK 的快照識別，三個欄位都要填 |
| 其他欄位 | 不知道就省略或填 `null`。確定沒有輸入時，`input` 填空字串 |

同一來源專案的同一個 `run_id` 只能加入一次。

## 統計

- **`tuning_evidence`**　可作為調校依據的案例。條件是已確認、結果為失敗、起因是 `instructions` 或 `tool_guidance`，而且 `instruction`、`input`、`harness`、`model` 都已知。不符合的原因列在各案例的 `blockers`。
- **`random_sample`**　隨機案例中已確認的筆數、失敗筆數與失敗率。尚未確認或已退回的列在 `not_counted`。因失敗而收集的案例不計入失敗率，沒有已確認的隨機案例時，失敗率為 `null`。

這些統計只供人判斷，不會自動決定是否開始調校。
