# 架構

說明 SDK 由哪些部分組成、一次調校怎麼進行，以及目前做不到什麼。內容對照 `main` 的 `5cb6c31`（2026-12-30）。

[架構圖（HTML）](architecture.html)，下載後用瀏覽器開啟 · [開發指南](development.md) · [開發計畫](plan.md) · [規格](spec.md) · 設定欄位見 [README](../README.md)

## 設計原則

- **引擎只產生候選。** 能不能採用，由 SDK 的控制層依事先登記的條件判定，最後由人執行 `apply`。
- **以 Harness² 為主，WikiSkill 為額外擴充。** 兩者共用同一套控制流程。
- **只能修改指令與工具說明。** 程式碼、hooks 與 plugin 必須和原版相同。
- **沒有強制採用。** 未通過或無法判定都會擋下。

## 組成

| 部分 | 程式位置 | 負責 | 不負責 |
| --- | --- | --- | --- |
| 控制層 | `cli.py`、`review/` | 檢查設定、保存快照、開跑檢查、選候選、驗收、採用 | 提出修改 |
| 引擎接法 | `engines/` | 核對引擎版本，把引擎的要求轉成外部命令，保留原生紀錄 | 決定候選能否採用 |
| 執行層 | `runtime/` | 執行所有外部命令，套用費用、環境變數與讀取限制，檢查可修改範圍 | 評分 |
| 外部命令 | 由使用者提供 | Agent 執行任務、editor 提出修改、評分器評分 | 安排流程、決定能否採用 |
| 案例紀錄 | `cases.py` | 保存與統計真實案例，供人挑選題目 | 自動建立任務或啟動調校 |

引擎不隨套件安裝。SDK 只接受 `engines/install.py` 釘選的 commit，而且 checkout 必須沒有修改。

`experiment.py`、`poc.py`、`demo_agent.py` 是早期的隔離執行驗證，使用另一種 `harness.json` 格式。`agent-tune` 不會用到它們。

## 一次調校的流程

| 步驟 | 命令 | SDK 做的事 | 提早結束的情況 |
| --- | --- | --- | --- |
| 1. 準備 | `run` | 檢查設定、任務與引擎版本，複製專案、任務與參考答案 | 設定有誤，不建立執行目錄 |
| 2. 開跑檢查 | `run` | 原版做訓練題並評分，至少一題確定答錯才繼續 | 全對為 `stopped`，沒有答錯但有題目無法判定為 `incomplete` |
| 3. 產生候選 | `run` | 引擎用訓練題試跑、修改與重測 | 引擎沒有做完為 `failed` |
| 4. 整理候選 | `run` | 由原版加上允許的修改重新組成 Harness² 候選 | 修改超出範圍的候選淘汰 |
| 5. 選候選 | `run` | 用驗證題比較原版與候選，凍結最好的一個 | 沒有候選勝過原版，保留原版 |
| 6. 驗收 | `evaluate` | 用保留題比較原版與凍結的候選 | `failed` 或 `undetermined` 都不能採用 |
| 7. 採用 | `apply` | 確認目標仍是當初的原版，備份後替換並留下收據 | 目標已改動，不寫入 |

- 步驟 2 與 5 只在設定檔登記 `acceptance` 時執行。沒有登記時仍可查看差異與評估，但不能採用。
- 費用達到上限時，`run` 的狀態為 `incomplete`，保留已完成的紀錄。
- `history_only` 只用歷史紀錄請 editor 起草 Lesson，狀態為 `draft`。它不載入引擎，也不產生候選。

### 兩套引擎的差別

| | Harness² | WikiSkill |
| --- | --- | --- |
| 修改對象 | `harness/` 內允許的檔案 | 單一 `SKILL.md` |
| 候選數量 | 每道訓練題最多一個 | 每輪最多一個 |
| 引擎自己的選擇 | 不看評分，比較匿名輸出。`k=1` 時不比較 | 驗證題平均分數須勝過目前最佳版本 |
| 歷史紀錄 | 不能取代試跑，只能用 `history_only` 產生草稿 | 可取代第一輪的訓練執行 |

引擎的選擇只留作紀錄，控制層會用驗證題重新比較。

`k=1` 且沒有重試時，Harness² 每道訓練題會執行 Agent 4 次、呼叫 editor 4 次（3 次修改、1 次反思）。這是帳務範例的實測次數，不含開跑檢查、選候選與驗收。提案未通過檢查時，引擎會重試一次。

## 誰看得到什麼

| 資料 | 引擎 | editor | Agent | 評分器 |
| --- | --- | --- | --- | --- |
| 訓練題 | 可以 | 可以 | 當次的一題 | 當次的一題 |
| 驗證題 | 只有 WikiSkill | 不提供 | 當次的一題 | 當次的一題 |
| 保留題 | 不提供 | 不提供 | 只在驗收時收到當次的一題 | 只在驗收時收到當次的一題 |
| 參考答案 | 不提供 | 不提供 | 不提供 | 只給 `evaluation_command` |
| 核准的經驗 | 不提供 | 只給 Harness² 的修改呼叫與 WikiSkill 的 `proposer` | 不提供 | 不提供 |
| 開跑檢查與驗收的評分 | 不提供 | 不提供 | 不提供 | 自己產生 |
| `selection_command` 的評分 | 只有 WikiSkill | 只有 WikiSkill | 不提供 | 自己產生 |

- **「不提供」不等於讀不到。** 沒有設定 `readable_paths` 時，Agent 與 editor 可以讀取執行者能讀的任何檔案，包括執行目錄裡的保留題與答案。
- **WikiSkill 的 editor 看得到訓練題對錯。** 它的原生流程會把每道訓練題的分數、對錯與回饋交給 editor，第二輪起還會附上先前各輪的驗證平均分數。「不讓 editor 知道訓練題錯在哪裡」只適用於 Harness²，WikiSkill 保留原生流程。

### 核准的經驗

設定 `approved_lessons` 後，editor 會多收到一份由人指定且已審閱的經驗。省略就是關閉。

- SDK 不會自動把這一輪的 Lesson 帶入下一輪，核准的經驗也不會放進引擎的原生經驗庫。
- 開始前會檢查格式、核准期限與來源任務。來源與驗證題或保留題的 ID 重疊時拒絕執行。換了 ID 的相同題目須由人檢查。
- 選擇、反思與 `maintainer` 不會收到。
- `report.json` 記錄每個版本被提供與引用的次數。引用不代表帶來改善。

## 介面

### 外部命令

所有命令都由 `runtime/commands.py` 的 `invoke()` 執行。命令從 stdin 收到一個 JSON 物件，並在 stdout 回傳 JSON。Agent 的輸出格式由評分器決定，但要回報費用或使用內建評分時也必須是 JSON。

| 設定欄位 | 收到 | 回傳 |
| --- | --- | --- |
| `agent_command` | 任務的 `id`、`instruction`、`input`，以及 `harness_file` | 任務結果 |
| `editor_command`（Harness²） | `role`、`label`、`mission`，修改呼叫可另有 `approved_lessons` | `text`，並直接修改工作目錄的 `harness/` |
| `editor_command`（WikiSkill） | `role`、`context`，`proposer` 可另有 `approved_lessons` | `patterns`、`skill` 或 `no_action` |
| `selection_command`（WikiSkill） | `task`、`output` | `score`，可附 `success`、`feedback` |
| `evaluation_command` | `task`、`output`、`reference`、`execution` | `score`，可附 `success`、`quality`、`behavior`、`evidence_refs` |

- 命令可回報 `usage.cost_usd`。登記 `acceptance` 時，評分器必須回傳布林值 `success`，否則該題無法判定。
- 每次執行都有自己的 `AGENT_TUNE_RUN_ID` 與 `AGENT_TUNE_TRACE_PATH`。
- 任務檔只有 `id`、`instruction`、`input` 會交給命令，其他欄位會被移除。

### 載入證據

Agent 必須在 Trace 寫入一筆 `harness_loaded` 事件，附上執行 ID、步驟 ID 與入口檔案的 SHA-256。雜湊不符或沒有事件時，該題列為 `harness_unverified`，不評分。

Harness² 候選修改了入口以外的檔案時，Agent 也要寫入 `harness_file_loaded`。缺少時驗收結果為 `undetermined`。

載入證據由 Agent 自己回報。它能發現接錯檔案，但不能防止 Agent 謊報。

### 執行目錄

每次 `run` 在 `output_dir` 建立一個以 `run_id` 命名的目錄。後續命令只讀這個目錄，不重新讀設定檔。

| 路徑 | 內容 |
| --- | --- |
| `report.json` | 設定、引擎版本、狀態、候選指紋、費用與選擇結果 |
| `initial-project/`、`tasks.json`、`evaluation-references.json` | 開始時的快照 |
| `approved-lessons.json` | 核准經驗的快照，有設定才建立 |
| `native/` | 引擎的原生紀錄 |
| `start-check/`、`selection/` | 開跑檢查與選候選的逐題結果 |
| `candidates/` | 重新組成的 Harness² 候選 |
| `evaluations/<eval_id>/report.json` | 驗收報告 |
| `adoptions/<id>/receipt.json` | 採用收據與備份位置 |
| `usage.jsonl` | 費用紀錄，設定 `budget.ledger` 時改用指定的檔案 |
| `scope-rejections.jsonl` | 超出可修改範圍的紀錄，有違規才建立 |

`output_dir` 另有跨執行共用的 `holdout-usage.jsonl`，記錄每次使用保留題。執行目錄含有任務、答案與模型輸出，不要放進 Git。

## 保護措施

- **可修改範圍**　Harness² 的修改用白名單檢查三次：候選試跑前、選候選前、`apply` 寫入前。新類型的檔案預設拒絕。
- **費用**　每次呼叫前先保留預估金額，超過上限就不啟動。付費命令成功卻沒有回報費用時，停止後續呼叫。
- **環境變數**　只傳入基本變數與設定檔列出的名稱。
- **讀取範圍**　設定 `readable_paths` 後，用 macOS 的 `sandbox-exec` 限制 Agent 與 editor。評分器不受限制。
- **內容核對**　快照、候選、人工規則與答案都記錄雜湊，之後被改動就拒絕繼續。
- **採用**　以改名替換目標，失敗時還原。原版留在目標專案的 `.agent-tune-backup-<id>`。

## 如何判讀結果

| 使用者想知道 | 看哪裡 | 還不能回答的部分 |
| --- | --- | --- |
| 歷史資料能證明什麼 | `history_only` 的狀態為 `draft`，成效標為 `unverified` | 歷史紀錄只能提供線索。是否改善必須重跑 |
| 原版已經全對，還是無法判定 | `status` 的 `start_check`：`all_passed` 或 `undetermined`，後者附每題原因 | 一般案例的失敗率是否達到 30%，SDK 不檢查 |
| 候選退步時，原版是否還在 | `source_preserved` 為 true 代表 `run` 期間專案沒有改變。`failed` 的候選不能 `apply` | 採用後才發現問題時，要從備份手動還原，沒有 `rollback` 命令 |
| 某條 Lesson 是否有用 | `lesson inspect` 的 `usage`：`cited`、`provided_in_context`、`untraceable` | 被引用不代表帶來改善，需要對照實驗 |

## 目前的限制

- **沒有真實模型的調校成效。** 完整調校流程只用寫死規則的假模型測過。真實模型只做過原版抽測，以及一題 Harness² 試跑，原版在那題就已答對。
- **不能視為完整沙箱。** 網路與本機帳號權限沒有限制。Agent 仍可能在執行時自行寫程式，白名單只管 Harness 檔案。
- **平台**　CLI 使用 `fcntl`，不支援 Windows。`readable_paths` 只支援 macOS。
- **不能續跑**　中斷或未預期的錯誤會讓 `report.json` 停在 `running`，須重新執行。
- **`undetermined` 可以一直重跑**　次數不受限制，只在 `holdout-usage.jsonl` 留下紀錄。
- **保留題重複使用只會提醒**　是否換題由人決定。
- **跨 SDK 串接**　Trace Normalization SDK 與 Evaluation SDK 的正式串接還沒有驗證。
- **經驗的效果**　載入與關閉已用寫死規則的 editor 測過，還沒有證據顯示經驗有用。`examples/` 內的 editor 尚未讀取核准的經驗。
- **30% 開始條件**　SDK 沒有實作，`examples/spreadsheetbench/screen.py` 只是範例工具。
