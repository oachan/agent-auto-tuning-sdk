# Agent Auto-Tuning SDK

透過同一套 `agent-tune` CLI 執行 Harness² 或 WikiSkill 的原生 Evolution Loop。開發者提供既有 Agent 指令與任務，SDK 串起執行證據、Lesson、候選 Harness 差異與獨立評估，供開發者審閱後決定是否採用。

[Notion 設計規格](https://app.notion.com/p/4393fec3cd3781c09fcecbf9a8e44f23) · [Evaluation SDK 設計](https://app.notion.com/p/3e93fec3cd3781fc9e01d2b6abff5150) · [本機 Agent Eval 技術設計](../agent-eval/technical-design.md)

## MVP 邊界

- **Agent 接入**只提供 Command-based Adapter。設定啟動指令、任務輸入與輸出、工作目錄、Trace 來源及評估入口。
- **原生流程**由 Engine Adapter 啟動，兩套引擎各自決定可修改的元件、學習流程及儲存格式。Harness² 跑完原生選擇後再做獨立評估。WikiSkill 保留原生驗證，外層另以共同測試集比較。
- **學習來源**涵蓋正規化後的歷史 Trace（如 JSONL 或 Langfuse）與可重跑的主動實驗。僅有歷史 Trace 時，可交付候選 Lesson 與證據，成效留待可重跑時評估。
- **追溯與採用**以 `run_id` 串聯引擎版本、任務順序、初始知識快照、Trace 步驟、原生 Lesson、候選差異與評估結果。缺少 Lesson 引用證據時標記「無法追溯」。原始工作目錄與實驗隔離，候選變更由人決定是否套用。

## PoC 起點

先驗證 Command Executor 的隔離與版本證據。用同一個 Agent 指令及同一個可重跑任務，分別在基準與候選工作目錄執行。每次保留執行識別碼、結束狀態、輸出位置、Trace 參照與實際載入的 Harness 版本。若無法確認載入版本，將該次比較標記為「無法確認」。

接著驗證 Harness² 的自訂任務與指令接入，並確認 WikiSkill 的實作版本、授權、原生流程與可匯出產物。兩種學習路徑的實作順序依 PoC 結果決定。評估介面以既有 Evaluation SDK 設計為對照，實際呼叫方式留待接入時驗證。

## MVP 驗收

- [ ] 同一 CLI 能分別完成 Harness² 與 WikiSkill 的一輪原生流程，並記錄實作版本。
- [ ] 基準與候選使用同一 Agent 指令，且兩次載入版本與 Trace 的關聯皆可驗證。
- [ ] 可查詢及匯出 Lesson，至少一個案例可回溯到原始證據，並能在下一輪檢查其引用情形。
- [ ] 共同評估使用未參與優化的任務，列出改善、退化、執行錯誤、成本與延遲。分別記錄評估失敗與任務答錯，以及優化成本與採用後單次執行成本。
- [ ] 實驗維持原始工作目錄完整，且未採用的候選差異與驗證結果可供重查。

規格中的 CLI 提案包含 `run --engine harness2|wikiskill`、`lesson list|inspect|export`、`diff`、`evaluate` 和 `apply`。目前雙引擎的本機流程已可執行，正式跨 SDK 整合驗收見 [實作計畫](plan.md)。

## 執行第一階段 PoC

在專案資料夾使用 Python 3.9 以上版本。範例以本機客服 Agent 回覆營業時間，使用同一指令依序載入兩版 Harness。

```sh
python3 -m agent_auto_tuning.poc --output-dir /tmp/agent-auto-tuning-sdk-poc
python3 -m unittest discover -s tests -v
```

每次執行都建立獨立的實驗目錄，並印出 `report.json` 的路徑。報告記錄原始工作目錄是否完整，以及兩次執行的 ID、結束狀態、版本證據、stdout、stderr 和 Trace 位置。各版本的路徑以 `baseline/` 或 `candidate/` 為基準。兩個目錄各含 `initial/` 知識及 Harness 快照，以及 Agent 實際執行的 `workspace/`。`candidate.diff` 位於實驗根目錄，可直接審閱兩版 Harness 的差異。

### 接入自己的命令

呼叫 `agent_auto_tuning.experiment.run_experiment`，傳入命令參數序列、可序列化為 JSON 的任務、包含 `harness.json` 和 `knowledge/` 的來源工作目錄、候選 Harness 檔案，以及工作目錄外的輸出位置。兩版 Harness 各有不同的 `version`。執行器透過 stdin 傳入同一份 JSON 任務，並提供 `AGENT_TUNE_RUN_ID` 與 `AGENT_TUNE_TRACE_PATH`。Agent 從實際載入的設定發出 JSONL `harness_loaded` 事件，包含 `run_id`、`step_id`、`version` 及原始檔案位元內容的 `sha256`。

版本驗證與命令狀態各自記錄。缺少可核對的載入證據時為 `unconfirmed`，載入版本與預期相異時為 `mismatch`。目錄隔離透過獨立複本提供，Agent 指令以目前使用者的權限執行。

## 用同一套 CLI 跑兩個原生引擎

MVP 使用 Python 3.12。從下列兩個來源取得對應 SHA 的乾淨 checkout，再安裝本專案。本機範例透過命令編輯器提供確定性的編輯，實際流程由上游引擎執行，全程可離線重跑。

| 引擎 | 驗證版本 |
| --- | --- |
| Harness² | [Apache-2.0，6868817518876de8fd170c6a8354daca273b6191](https://github.com/google-research/harness2/tree/6868817518876de8fd170c6a8354daca273b6191) |
| WikiSkill | [MIT，v0.2.1，da6984caca09d5f81b2336cf3067b59c0c18bb1e](https://github.com/Stahl-G/wikiskill/tree/da6984caca09d5f81b2336cf3067b59c0c18bb1e) |

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install .
harness_config=$(.venv/bin/python examples/ledger/setup.py --engine-source /path/to/harness2 --output /tmp/ledger-harness2)
wiki_config=$(.venv/bin/python examples/ledger/setup.py --engine-source /path/to/wikiskill --output /tmp/ledger-wikiskill)
harness_run=$(.venv/bin/agent-tune run --engine harness2 --config "$harness_config")
wiki_run=$(.venv/bin/agent-tune run --engine wikiskill --config "$wiki_config")
.venv/bin/agent-tune lesson export --run "$harness_run"
.venv/bin/agent-tune lesson list --run "$wiki_run"
.venv/bin/agent-tune diff --run "$harness_run" --candidate ledger-train-2:seq
.venv/bin/agent-tune evaluate --run "$harness_run" --candidate ledger-train-2:seq --repeats 2
.venv/bin/agent-tune evaluate --run "$wiki_run" --repeats 2
```

`run` 回傳實驗目錄。目錄名稱為實驗 ID，保留 `report.json`、原生引擎產物、命令輸入輸出、初始專案與知識快照。原生控制器訊息見 `native/controller.log`。有多個候選時，可從 `diff` 的提示取得候選 ID。用 `lesson inspect --run "$wiki_run" <lesson-id>` 查看候選、原生紀錄、Trace 與步驟；`cited` 表示外部編輯命令留下明確引用，`provided_in_context` 表示只能確認當輪看得到該 Lesson。

審閱後可在獨立工作目錄套用，例如先複製 `examples/ledger/project`，再執行 `agent-tune apply --run "$wiki_run" --target /path/to/copy`。套用前比對目標 Harness 與實驗基準，成功時保留原版及採用收據。用 `setup.py --editor-variant tie` 可重現 WikiSkill 保留原有 Skill、另存平手提案的情境。

### 命令與資料契約

- 設定檔提供 `project`、`tasks`、`engine_source`、`output_dir`、`agent_command` 和 `editor_command`。每組命令用 argv 陣列與 JSON stdin。腳本使用絕對路徑，或放在各自的命令工作目錄。Harness² 初始元件放在 `project/harness/`，WikiSkill 初始 Skill 放在 `project/SKILL.md`。任務的 `harness_file` 指向當次工作目錄內的實際載入入口。
- Harness² 編輯命令收到 `role=harness2`、`label`、`mission`，以原生 context 為工作目錄，依上游契約原地編輯 `harness/` 並回傳 `{"text":"..."}`。WikiSkill 的 `maintainer` 收到訓練紀錄、Trace 與 Wiki context，回傳帶來源 ID 的 `patterns`。其 `proposer` 回傳 `skill` 或 `no_action`。兩者的可重跑命令見 [帳務範例](examples/ledger/command.py)。
- WikiSkill 使用 `selection_command` 對 `validation` 任務的輸出評分，原生控制器執行採用或保留原版。共同的 `evaluation_command` 另在保留集執行，收到任務、輸出、Trace 和選填的私有參考答案。回傳有限數值 `score`，可附 `success`、`feedback`、`quality`、`behavior`、`evidence_refs`。使用 `evaluation_version` 記錄評估器版本。若回傳 `evidence_refs`，每筆需用 `run_id` 與 `step_id` 指向當次 Trace 的唯一事件，無法核對時記為評估錯誤。命令如在 JSON stdout 回傳 `usage.cost_usd`，報告會列出成本與覆蓋率，保留未知值。
- `trace_jsonl` 接收由外部正規化後整理的歷史紀錄，每行含 `task_id`、`task_sha256`、`harness_sha256`、`run_id`、`source`（`provider` 與 `ref`）、`stdout` 及 `events`。`task_sha256` 依 `history.task_digest` 計算。同批紀錄使用同一個來源 provider。每個事件帶相符的 run ID 與唯一的 step ID，並含可核對 Harness 雜湊的載入事件。WikiSkill 第一輪可用相符歷史結果代替訓練重跑。設定 `history_only: true` 時，編輯器可從歷史資料產生草稿，改善成效標為待驗證。正式 Trace Normalization SDK 的輸出映射和 Langfuse 真實資料尚待整合測試。 [Trace Normalization SDK 設計](https://app.notion.com/p/4393fec3cd378132beb6caecfcbe7a7f)

本機驗證使用確定性的帳務 Agent、編輯器和評估命令。正式 Evaluation SDK 的程式入口尚未找到，現有入口依設計契約接受獨立評估命令。

```sh
AGENT_TUNE_TEST_HARNESS2=/path/to/harness2 \
AGENT_TUNE_TEST_WIKISKILL=/path/to/wikiskill \
python3.12 -m unittest discover -s tests -v
```
