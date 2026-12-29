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

同樣的流程可使用 `harness2`，並用另一個目錄初始化範例。有登記採用門檻時，`run` 會用驗證集選出一個候選，後續命令預設使用它。想看其他候選的差異，先用 `status` 查看 ID，再將 `--candidate <id>` 傳給 `diff`。實驗資料保存在初始化目錄內的 `runs/`，包含 Trace、原生產物、快照和報告。

| 引擎 | 釘選版本 |
| --- | --- |
| Harness² | [Apache-2.0，6868817](https://github.com/google-research/harness2/tree/6868817518876de8fd170c6a8354daca273b6191) |
| WikiSkill | [MIT，v0.2.1，da6984c](https://github.com/Stahl-G/wikiskill/tree/da6984caca09d5f81b2336cf3067b59c0c18bb1e) |

用 `lesson inspect --run "$run" <lesson-id>` 查看來源 Trace、步驟與候選。審閱和評估後，可先複製範例的 `ledger/project/`，再執行 `agent-tune apply --run "$run" --target /path/to/copy`。只有通過驗收的候選才能套用。套用時比對目標 Harness 是否仍是當初的版本，成功後保留原版和採用收據。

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

[dummy agent](examples/dummy_agent/README.md) 是只有一份指令與兩個工具說明的問答 Agent，題目、評分與模型都能替換，適合先驗證調校流程。預設用假模型，不產生費用。

[SpreadsheetBench 範例](examples/spreadsheetbench/README.md) 用公開的 Excel 題目測試，模型寫的程式在隔離容器內執行，並可在調校前先測原版的失敗率。

### 費用與執行限制

接上付費模型前，在設定檔加入以下欄位。

```json
{
  "budget": {
    "max_usd": 50,
    "estimates_usd": {"agent_command": 0.09, "editor_command": 0.2, "selection_command": 0, "evaluation_command": 0},
    "ledger": "round-1.jsonl"
  },
  "env": ["ANTHROPIC_API_KEY"],
  "readable_paths": ["./reference-docs"]
}
```

- **`budget`**　每次呼叫前先保留預估費用，加上已用金額超過 `max_usd` 就停止。命令結束後改用 stdout 回報的 `usage.cost_usd`。預估大於 0 的命令成功卻沒回報費用時，視為用量不明並停止。逾時或失敗且沒回報時，以預估費用計入。預估設為 0 代表該命令不使用付費模型。單次實際費用高於預估時，總額可能略微超出上限，預估值宜取偏高的數字。
- **`ledger`**　同一輪的多次執行指定同一個檔案，就會共用上限。省略時每次執行各自計算，`evaluate` 計入原本的執行。
- **`env`**　命令只收到 `PATH`、`HOME` 等基本變數與這裡列出的名稱。紀錄不保存變數值。
- **`readable_paths`**　設定後，Agent 與 editor 只能讀取工作目錄、命令本身的檔案、Python 環境、系統檔案與列出的路徑，讀不到任務檔、答案與其他執行紀錄。不需要額外路徑時設為空陣列。僅支援 macOS，使用系統內建的 `sandbox-exec`。網路與其他本機權限不受限制，不能視為完整沙箱。

未設定 `budget` 或 `readable_paths` 時會顯示警告並照常執行。因費用停止的執行標為 `incomplete`，已完成的紀錄會保留，但不能採用。

### 記錄真實案例

`agent-tune case` 保存真實執行的案例，供人挑選調校題目。只有經人確認、起因是指令或工具使用說明的失敗，才列為調校依據。欄位與流程見 [案例紀錄格式](docs/case-record.md)。

### 選候選與採用門檻

在設定檔加入 `acceptance`，條件會隨執行一起保存，之後不能更改。沒有登記的執行仍可查看差異與評估報告，但不能 `apply`。

```json
{
  "acceptance": {
    "training": {"repeats": 1},
    "validation": {"min_additional_correct": 1, "repeats": 1},
    "holdout": {"min_additional_correct": 6, "repeats": 3, "manual_rule": "./manual-harness"},
    "must_not_worsen": ["quality.wrong", "quality.other_content_kept"]
  }
}
```

1. **開跑檢查**　引擎啟動前，`run` 先讓原版做一次 `train` 任務並評分。全部答對時狀態為 `stopped`，不啟動引擎，也不呼叫 editor。至少一題確定答錯才繼續。沒有確定答錯、但有題目無法判定時，狀態為 `incomplete`，並列出每題原因。Agent 執行錯誤與評分器故障不算答錯。
2. **選候選**　引擎結束後，`run` 用 `validation` 任務比較原版與各候選，凍結答對最多的一個。同分時取 `status` 列出的第一個。內容與原版相同或重複的候選不會重跑。沒有候選勝過原版時就停止，不能進入驗收。
3. **驗收**　`evaluate` 用 `holdout` 任務比較原版與凍結的候選，結果為 `passed`、`failed` 或 `undetermined`。
4. **採用**　只有 `passed` 才能 `apply`，沒有略過選項。

| 設定 | 說明 |
| --- | --- |
| `training.repeats` | 選填，開跑檢查每題執行幾次，預設為 1。每次都答對才算通過 |
| `min_additional_correct` | 至少要比原版多答對幾題。`holdout` 必填，`validation` 預設為 1 |
| `validation` 與 `holdout` 的 `repeats` | 每題重跑次數，取多數，須為奇數。`holdout` 必填，`validation` 預設為 1 |
| `must_not_worsen` | 評分器回傳的 `quality` 或 `behavior` 欄位。數值視為錯誤數，不能增加。布林值不能由 true 變 false。重跑時比較兩邊最差的一次 |
| `protected_tasks` | 選填。原版答對時，候選也必須答對的 `holdout` 任務 ID |
| `manual_rule` | 選填。人工規則版本的完整 `harness/` 目錄或 `SKILL.md`，須放在 `project` 外。其他條件都通過後才執行，候選答對的題數不能比它少 |
| `max_p_value` | 選填，未設定就不檢查。以結果有變的題目做雙尾符號檢定 |
| `max_cost_ratio` | 選填，未設定就不檢查。候選每題的 Agent 費用除以原版的上限 |

- 評分器必須回傳布林值 `success`。使用內建評分時，參考答案也要包含 `train` 與 `validation` 任務。`acceptance` 需要同時設定 `budget`。
- 有題目無法判定、修改的檔案缺少載入證據、驗收時有呼叫的費用不明或費用上限用完時，結果為 `undetermined`，同樣不能採用。已確定違反任一條件時為 `failed`。
- 開跑檢查的費用計入 `budget`，結果存於 `start-check/report.json`，`status` 會顯示題數、執行次數與有回報費用的次數。結果不會傳給引擎或 editor。沒有登記 `acceptance` 的設定檔不做這項檢查，流程與舊版相同。
- 已登記 `acceptance` 的舊設定檔會自動加上這項檢查。使用內建評分時，須先補上 `train` 任務的參考答案，否則 `check` 與 `run` 會報錯。
- `passed` 與 `failed` 是最終結果，不能重跑。`undetermined` 可以由人排除問題後再執行一次 `evaluate`。
- 每次使用保留集都會記錄在 `output_dir` 的 `holdout-usage.jsonl`。同一組題目用過時會提醒，是否更換由人決定。

### 載入核准的經驗

在設定檔加入 `approved_lessons`，值為經驗檔路徑，`run` 就會把其中的經驗交給 editor。省略代表關閉，editor 收到的內容與未支援此功能的版本相同。用兩份只差這個欄位的設定檔各執行一次，就能比較有無經驗的差別。

```json
{
  "format": "approved-lessons/0.1",
  "purpose": "optimizer_input",
  "lessons": [{
    "lesson_id": "urn:example:lesson:signed-ledger",
    "revision_id": "urn:example:lesson:signed-ledger:1",
    "statement": "帳務同時包含收入與退款時，只加總正數會高估淨額。",
    "recommendation": "Include all signed amounts, including negative amounts.",
    "applicability": "任務要求計算淨額，且金額以正負號表示方向。",
    "limitations": ["任務只要求計算收入時不適用。"],
    "evidence_task_ids": ["ledger-history-1"],
    "approval": {"approved_by": "reviewer-1", "approved_at": "2026-12-29T00:00:00Z", "expires_at": null, "binding_id": null}
  }]
}
```

- **只載入人指定的版本**　SDK 不會自動挑選，也不會把這一輪產生的 Lesson 自動帶入下一輪。
- **所有欄位都要填**　未知欄位、空清單、重複的 ID、過期的核准都會在開始前被拒絕。`expires_at` 與 `binding_id` 可為 `null`。`approved_by` 使用代號，不寫 email。檔案須放在 `project` 外。
- **避免洩漏答案**　`evidence_task_ids` 列出經驗來自哪些任務，與 `validation` 或 `holdout` 重疊就拒絕。這只能比對 ID，換了 ID 的相同題目須由人檢查。
- **editor 收到的內容**　Harness² 的修改呼叫與 WikiSkill 的 `proposer` 會多收到 `approved_lessons`，只含 `revision_id`、`statement`、`recommendation`、`applicability` 與 `limitations`。選擇、反思與 `maintainer` 不會收到，內容也不會放進原生經驗庫。
- **引用**　editor 實際採用時，在回覆加上 `approved_lesson_refs`，列出 `revision_id`。自訂 editor 要自行把經驗交給模型並回報引用。全部沒有引用時，`run` 會顯示警告。`examples/` 內的 editor 目前不讀取這個欄位。
- **紀錄**　執行目錄保存 `approved-lessons.json` 快照。`report.json` 與 `status` 的 `approved_lessons` 列出檔案雜湊、版本，以及每個版本被提供與引用的次數。引用沒有收到的版本會列入 `invalid_references`，不計次。引用不代表該經驗造成改善。

### 可修改的檔案

Harness² 候選只能修改 `systemprompt.md`、`guardrails.md`、`LongTermMEMORY.md`、`tool_descriptions/tool_guidance.md`、`skills/<name>/SKILL.md` 與 `sub_agents/<name>/AGENT.md`。腳本、hooks、plugin 與其他檔案必須和原版相同。試跑前、保留集評估前與 `apply` 前各檢查一次，違規會記錄在執行目錄的 `scope-rejections.jsonl`，不提供略過選項。舊版 SDK 產生的 Harness² 執行沒有這項檢查，須重跑後才能評估或採用。舊版 WikiSkill 執行沒有登記採用門檻，也須重跑後才能採用。

### 程式碼結構

| 位置 | 職責 |
| --- | --- |
| `agent_auto_tuning/engines/` | 原生引擎版本、安裝與 Harness²／WikiSkill adapter |
| `agent_auto_tuning/runtime/` | 命令執行、費用與讀取限制、可修改檔案白名單、工作區快照與歷史 Trace 匯入 |
| `agent_auto_tuning/review/` | Lesson 與候選差異讀取、驗證集選候選、獨立評估、採用門檻、候選採用 |
| `agent_auto_tuning/cases.py` | 真實案例的保存、人工確認與統計 |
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
