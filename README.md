# Agent Auto-Tuning SDK

透過同一套 `agent-tune` CLI 執行 Harness² 或 WikiSkill 的原生 Evolution Loop。開發者提供既有 Agent 指令與任務，SDK 串起執行證據、Lesson、候選 Harness 差異與獨立評估，供開發者審閱後決定是否採用。

[Notion 設計規格](https://app.notion.com/p/4393fec3cd3781c09fcecbf9a8e44f23) · [Evaluation SDK 設計](https://app.notion.com/p/3e93fec3cd3781fc9e01d2b6abff5150)

[實作意圖](docs/intent.md) · [規格與驗收](docs/spec.md) · [實作計畫](docs/plan.md)

## 快速開始

需要 Python 3.12 和 Git。使用以下指令安裝 SDK、取得指定版本的 WikiSkill，並跑本機帳務範例。下載完成後，範例可離線重跑，無須 API 金鑰。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install .
engine=$(.venv/bin/agent-tune install-engine wikiskill --directory ./engines)
config=$(.venv/bin/agent-tune init --engine-source "$engine" --directory ./ledger-run)
.venv/bin/agent-tune check --engine wikiskill --config "$config"
run=$(.venv/bin/agent-tune run --engine wikiskill --config "$config")
.venv/bin/agent-tune status --run "$run"
.venv/bin/agent-tune lesson list --run "$run"
.venv/bin/agent-tune diff --run "$run"
.venv/bin/agent-tune evaluate --run "$run" --summary
```

範例預期第一題 improved、第二題 unchanged，配對數 2/2。完整報告路徑印在 stdout。接入自己的 Agent 前請讀 [接入指南](agent_auto_tuning/ledger_example/GUIDE.md)，wheel 使用者可直接開啟初始化後的 `ledger-run/ledger/GUIDE.md`。

同樣的流程可使用 `harness2`，並用另一個目錄初始化範例。有多個候選時，先用 `status` 查看 ID，再將 `--candidate <id>` 傳給 `diff`、`evaluate` 或 `apply`。實驗資料保存在初始化目錄內的 `runs/`，包含 Trace、原生產物、快照和報告。

| 引擎 | 釘選版本 |
| --- | --- |
| Harness² | [Apache-2.0，6868817](https://github.com/google-research/harness2/tree/6868817518876de8fd170c6a8354daca273b6191) |
| WikiSkill | [MIT，v0.2.1，da6984c](https://github.com/Stahl-G/wikiskill/tree/da6984caca09d5f81b2336cf3067b59c0c18bb1e) |

用 `lesson inspect --run "$run" <lesson-id>` 查看來源 Trace、步驟與候選。審閱和評估後，可先複製範例的 `ledger/project/`，再執行 `agent-tune apply --run "$run" --target /path/to/copy`。套用時比對目標 Harness 是否仍是當初的版本，成功後保留原版和採用收據。

### 從 wheel 安裝

維護者可在專案根目錄執行 `uv build --wheel`，從 `dist/` 取得 wheel。使用者收到檔案後可直接安裝。安裝後從上方快速開始的 `engine=` 那一行接續執行。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install ./agent_auto_tuning_sdk-0.1.1-py3-none-any.whl
.venv/bin/agent-tune --help
```

wheel 包含 CLI、引擎 adapter 和帳務範例。原生引擎各有版本，使用 Git 執行 `agent-tune install-engine` 下載，或在 `init --engine-source` 指定已取得的 checkout。

### 用自有任務試跑

[輪詢範例](examples/polling/README.md) 展示自訂 Agent、editor、選擇器和獨立評分器。從原始碼執行時，在根目錄安裝 SDK，將範例指令中的 `polling/prepare.py` 改為 `examples/polling/prepare.py`，接入說明見[指南](agent_auto_tuning/ledger_example/GUIDE.md)。

### 程式碼結構

| 位置 | 職責 |
| --- | --- |
| `agent_auto_tuning/engines/` | 原生引擎版本、安裝與 Harness²／WikiSkill adapter |
| `agent_auto_tuning/runtime/` | 命令執行、工作區快照與歷史 Trace 匯入 |
| `agent_auto_tuning/review/` | Lesson 與候選差異讀取、獨立評估、候選採用 |
| `agent_auto_tuning/ledger_example/` | 隨套件安裝的可執行帳務範例 |

`agent_auto_tuning/cli.py` 是 `agent-tune` 的命令入口，`setup.py` 負責初始化範例。

### 命令與資料契約

- 設定檔提供 `project`、`tasks`、`engine_source`、`output_dir`、`agent_command` 和 `editor_command`。每組命令用 argv 陣列與 JSON stdin。腳本使用絕對路徑，或放在各自的命令工作目錄。Harness² 初始元件放在 `project/harness/`，WikiSkill 初始 Skill 放在 `project/SKILL.md`。任務的 `harness_file` 指向當次工作目錄內的實際載入入口。
- Harness² 編輯命令收到 `role=harness2`、`label`、`mission`，以原生 context 為工作目錄，依上游契約原地編輯 `harness/` 並回傳 `{"text":"..."}`。WikiSkill 的 `maintainer` 收到訓練紀錄、Trace 與 Wiki context，回傳帶來源 ID 的 `patterns`。其 `proposer` 回傳 `skill` 或 `no_action`。兩者的可重跑命令見 [帳務範例](agent_auto_tuning/ledger_example/command.py)。
- WikiSkill 使用 `selection_command` 對 `validation` 任務的輸出評分，原生控制器執行採用或保留原版。共同的 `evaluation_command` 另在保留集執行，收到任務、輸出、Trace 和選填的私有參考答案。回傳有限數值 `score`，可附 `success`、`feedback`、`quality`、`behavior`、`evidence_refs`。使用 `evaluation_version` 記錄評估器版本。若回傳 `evidence_refs`，每筆需用 `run_id` 與 `step_id` 指向當次 Trace 的唯一事件，無法核對時記為評估錯誤。命令如在 JSON stdout 回傳 `usage.cost_usd`，報告會列出成本與覆蓋率，保留未知值。
- `trace_jsonl` 接收由外部正規化後整理的歷史紀錄，每行含 `task_id`、`task_sha256`、`harness_sha256`、`run_id`、`source`（`provider` 與 `ref`）、`stdout` 及 `events`。`task_sha256` 依 `history.task_digest` 計算。同批紀錄使用同一個來源 provider。每個事件帶相符的 run ID 與唯一的 step ID，並含可核對 Harness 雜湊的載入事件。WikiSkill 第一輪可用相符歷史結果代替訓練重跑。設定 `history_only: true` 時，編輯器可從歷史資料產生草稿，改善成效標為待驗證。正式 Trace Normalization SDK 的輸出映射和 Langfuse 真實資料尚待整合測試。 [Trace Normalization SDK 設計](https://app.notion.com/p/4393fec3cd378132beb6caecfcbe7a7f)

內建評估器讀取 `evaluation_references`，逐題核對 stdout JSON 的指定欄位。所有指定欄位相符得 1 分，其他欄位可省略驗證。保留集與參考答案獨立於引擎訓練。設定 `evaluation_command` 時可改用自訂評估器。正式跨 SDK 驗收仍列在 [實作計畫](docs/plan.md)。

```sh
AGENT_TUNE_TEST_HARNESS2=/path/to/harness2 \
AGENT_TUNE_TEST_WIKISKILL=/path/to/wikiskill \
python3.12 -m unittest discover -s tests -v
```
