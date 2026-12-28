# 自訂 Agent 試用包｜停止多餘輪詢

使用 Python 3.12 和 Git。解壓縮後在含有 polling/ 的目錄執行以下命令。第一次下載 WikiSkill 需連網，已有指定版本時可將 engine 設為本機乾淨 checkout 的絕對路徑。每次重跑請使用新的 pilot 目錄。

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --no-index ./agent_auto_tuning_sdk-0.1.1-py3-none-any.whl
engine=$(agent-tune install-engine wikiskill --directory ./engines)
config=$(python polling/prepare.py "$engine" pilot)
agent-tune check --engine wikiskill --config "$config"
run=$(agent-tune run --engine wikiskill --config "$config")
agent-tune status --run "$run"
agent-tune diff --run "$run"
report=$(agent-tune evaluate --run "$run" --repeats 2 --summary)
python -m json.tool "$report"
```

## 預期結果

這個離線範例以固定規則產生候選，無須 API 金鑰。原版抵達終態後會再確認一次，候選改成第一次遇到 done 或 failed 就停止。pending 時要繼續，若全部為 pending 就回報 pending。保留集五題各跑兩次，預期 6 次改善、4 次持平、10 次可配對。檢查報告中 cases 的 quality.correct、behavior.calls 和 behavior.expected，依 gate.md 判斷是否值得採用。

## 改成自己的任務

1. 先讀 GUIDE.md。prepare.py 展示如何組合設定，project/SKILL.md 是初始規則。
2. 替換 agent.py 與 edit.py，變更 tasks.json 及 refs.json。保留題與答案放在 project 外。
3. select_poll.py 負責引擎內的選擇，只讀 task 和 output。judge.py 在保留集以 Trace 和獨立答案判分。修改後更新 prepare.py 的 evaluation_version。
4. 新建實驗，再比較結果。候選退化或評估不完整時先保留原版。
