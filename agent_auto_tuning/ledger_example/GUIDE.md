# 從帳務範例接入自己的 Agent

以初始化目錄的 config.json 為起點。先跑完帳務範例，再另建目錄接入自有任務。範例 editor 採用預先寫好的帳務規則，換任務時也要換 editor。

## 1. 決定要調校的檔案

- WikiSkill 讀取 project 下的 `SKILL.md`，需要 train、validation。原生評分使用 selection_command。
- Harness² 讀取 project 下的 `harness/systemprompt.md`，用 train 產生候選。初次接入建議只放一題 train，讓 diff 指向單一候選。
- 設定檔的 project、tasks、output_dir、engine_source 等路徑相對於 config.json。output_dir 放在 project 外。命令用 argv 陣列，指定直譯器與腳本的絕對路徑。每次啟動的工作目錄可能不同。
- 沿用 tasks.json 的 train、validation、holdout 三組陣列。每題有跨組唯一的字串 id、instruction、選填 input。評估需非空 holdout，答案放在 project 外的 evaluation_references，或自訂 evaluation_command。

## 2. 包裝 Agent 指令

命令從 stdin 讀一個 JSON，stdout 只印任務結果，日誌送 stderr。下例的 run_agent 換成自己的函式，讓實際執行使用收到的指令內容。

```python
import hashlib, json, os, sys
from pathlib import Path

task = json.load(sys.stdin)
raw = Path(task["harness_file"]).read_bytes()
run_id = os.environ["AGENT_TUNE_RUN_ID"]
event = {"event": "harness_loaded", "run_id": run_id, "step_id": "load",
         "sha256": hashlib.sha256(raw).hexdigest()}
trace = Path(os.environ["AGENT_TUNE_TRACE_PATH"])
trace.write_text(json.dumps(event) + "\n", encoding="utf-8")
result = run_agent(task["instruction"], task.get("input"), raw.decode("utf-8"))
print(json.dumps(result))
```

每次執行只記一筆 harness_loaded。後續事件以 JSONL 追加、共用 run_id、各自使用唯一 step_id。載入固定的專案檔會讓候選無法生效。載入 `harness/` 內的其他檔案時，另記 `{"event": "harness_file_loaded", "path": "skills/<name>/SKILL.md", "sha256": ...}`，path 相對於 harness 目錄。評估報告的 `load_coverage` 會列出候選修改過、卻沒有載入證據的檔案。完整可跑實例在同目錄 command.py。

命令只收到基本環境變數。需要 API 金鑰等變數時，把名稱列入設定檔的 `env`。使用付費模型前，先設定 `budget` 與 `readable_paths`，並在 stdout JSON 回報 `usage.cost_usd`。欄位說明見 SDK 的 README。

## 3. 讓 editor 產生候選

每次呼叫都回傳一個 JSON。先按 command.py 的 edit 函式替換任務規則。

| 引擎與分支 | 動作與回傳 |
| --- | --- |
| Harness² 的 label 以 experience. 開頭 | 依 mission 在 text 中提供 edits 和 experience 區塊，保留 cue、lesson、evidence、confidence |
| Harness² 的 label 以 select. 開頭 | 讀 candidates 下的實際候選，在 text 中回傳 why 與 choice 程式碼區塊。k=1 可能略過此步 |
| Harness² 其餘編輯任務 | 依 mission 在當前目錄修改 harness/systemprompt.md，回傳 {"text":"修改理由"}。實際引用歷史經驗時才附 lesson_refs |
| WikiSkill maintainer | 從 context.training_records 取得 source_id，回傳 {"patterns":[{"name":"名稱","content":"規則","sources":["實際來源 ID"]}]} |
| WikiSkill proposer | 讀取 context.wiki，回傳 {"skill":"完整新版內容","note":"原因"} 或 {"no_action":true,"note":"原因"}。引用時用 pattern_refs 記錄對應 source_id |

設定 `approved_lessons` 時，Harness² 的編輯任務與 WikiSkill proposer 會多收到同名欄位。把內容交給模型，實際採用時在回覆加上 `"approved_lesson_refs": ["<revision_id>"]`。格式見 SDK 的 README。

## 4. 評分、判讀與採用

selection_command 收到 task 及字串 output。evaluation_command 另收到 reference 和 execution，內含 run_id、harness_sha256、trace_jsonl。評分器可用 json.loads 解析 output，回傳例如 {"score":1,"success":true}。自訂評估時同步設定 evaluation_version。內建評分器則讀取以任務 ID 為鍵的預期欄位物件，逐欄比對 JSON。登記採用門檻時，train、validation 與 holdout 都要有答案，否則只需要 holdout。

執行 check 確認設定與引擎版本，再 run。用 status 查看候選 ID。登記採用門檻後，run 會先檢查原版在 train 是否有答錯，全部答對就以 stopped 結束。之後用 validation 選出一個候選，diff、evaluate 與 apply 預設使用它。

```sh
# 在初始化目錄執行，使用 Python 3.12 虛擬環境
agent-tune check --engine wikiskill --config config.json
run=$(agent-tune run --engine wikiskill --config config.json)
agent-tune status --run "$run"
agent-tune diff --run "$run"
report=$(agent-tune evaluate --run "$run" --summary)
python -m json.tool "$report"
```

上面命令假設已啟用虛擬環境，使用 Harness² 時將兩處 wikiskill 改成 harness2。摘要印到 stderr，完整檔案路徑留給 report。

- 配對不足或 unresolved 時先查 cases 的兩側 status。harness_unverified 要核對載入事件和檔案雜湊，execution_error 查 run.stderr，evaluation_error 查 error 與評分器輸出。
- improved 表示分數依設定方向改善。檢查每題 success、行為、成本覆蓋率及關鍵退化。即使分數提高，若出現提早停止等關鍵退化，保留原版。
- 設定檔的 acceptance 登記採用門檻，欄位見 SDK 的 README。evaluate 結果為 passed 時才能 apply，failed 與 undetermined 都會擋下。沒有登記門檻的執行不能採用。apply 仍由使用者明確呼叫。先保存 run_id、candidate_id、eval_id 與決定。確認採用後，在實驗目錄外的原版副本執行 apply，保存回傳收據及 backup 路徑。
