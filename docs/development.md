# 開發指南

給修改這個 SDK 的人。使用方式見 [README](../README.md)，組成與流程見 [架構](architecture.md)。

## 準備環境

需要 Python 3.12、Git，以及 macOS 或 Linux。SDK 沒有第三方 Python 相依套件。在 repository 根目錄執行：

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
export AGENT_TUNE_TEST_HARNESS2=$(.venv/bin/agent-tune install-engine harness2 --directory ./engines)
export AGENT_TUNE_TEST_WIKISKILL=$(.venv/bin/agent-tune install-engine wikiskill --directory ./engines)
```

`.venv/` 與 `engines/` 已列入 `.gitignore`。

## 測試

```sh
.venv/bin/python -m unittest discover -s tests
.venv/bin/python -m unittest tests.test_acceptance
```

第一行執行全部，第二行只跑一個模組。`test_approved_lessons` 要改用 `discover -s tests -p test_approved_lessons.py`，因為它會匯入同目錄的其他測試。測試使用假模型，不會產生費用。

`5cb6c31` 於 2026-12-30 在 macOS 執行 81 項，77 項通過、4 項略過。略過的是需要 Docker 的 SpreadsheetBench 測試。

**略過不等於通過。** 沒有設定引擎路徑時，會略過完整的引擎流程，結果仍顯示 `OK`。提交前要確認略過的項目與原因。

| 測試 | 涵蓋範圍 | 額外需求 |
| --- | --- | --- |
| `test_native_workflows` | 兩套引擎從 `run` 到 `apply`、開跑檢查、歷史紀錄 | 兩套引擎 |
| `test_acceptance`、`test_evaluation` | 選候選、門檻判定、逐題比較 | 無 |
| `test_limits` | 費用、環境變數、讀取限制、載入證據 | 讀取限制需要 macOS |
| `test_scope` | 可修改範圍與反例 | 無 |
| `test_approved_lessons` | 核准經驗的檢查、載入與引用紀錄 | 兩套引擎 |
| `test_cases` | 案例紀錄 | 無 |
| `test_experiment` | 早期的隔離執行驗證 | 無 |
| `test_dummy_agent` | 問答範例 | Harness² |
| `test_notion_example` | Notion 連結範例 | macOS 與 Harness² |
| `test_spreadsheetbench_example` | 試算表範例 | 部分需要 Docker 與 Harness²，見[範例說明](../examples/spreadsheetbench/README.md#測試) |

目前沒有 CI，測試結果要寫在 PR。

## 程式位置

| 要改的內容 | 檔案 | 對應測試 |
| --- | --- | --- |
| 命令列、設定檢查、`run` 的順序 | `cli.py` | `test_native_workflows` |
| 執行外部命令、載入證據 | `runtime/commands.py` | `test_limits`、`test_native_workflows` |
| 費用、環境變數、讀取限制 | `runtime/limits.py` | `test_limits` |
| 可修改的檔案 | `runtime/scope.py` | `test_scope` |
| 核准的經驗 | `runtime/lessons.py`、`engines/` | `test_approved_lessons` |
| 歷史紀錄匯入 | `runtime/history.py` | `test_native_workflows` |
| 開跑檢查、選候選、採用資格 | `review/selection.py` | `test_acceptance` |
| 門檻計算，不執行命令 | `review/acceptance.py` | `test_acceptance` |
| 逐題執行與評估報告 | `review/evaluation.py` | `test_evaluation`、`test_acceptance` |
| 讀取原生候選與 Lesson | `review/artifacts.py` | `test_native_workflows` |
| 寫入目標專案 | `review/adoption.py` | `test_scope`、`test_acceptance` |

## 修改時必須維持的規則

1. **外部命令一律經過 `invoke()`。** 直接使用 `subprocess` 會繞過費用、環境變數與讀取限制。
2. **控制層的評分不交給引擎或 editor。** `test_start_check_scores_never_reach_the_engine_or_editor` 會檢查開跑檢查的評分。
3. **保留題只用於 `evaluate`。** 每次使用前先寫入 `holdout-usage.jsonl`。
4. **不確定就擋下。** 缺少評分、載入證據或費用時，結果是 `undetermined`，不能當成答錯或通過。
5. **不提供略過選項。** 放寬可修改範圍或採用條件，要先由專案負責人決定。
6. **紀錄不寫入金鑰。** 環境變數只記名稱，不記值。

### 更新引擎版本

1. 修改 `engines/install.py` 的 commit。
2. 重新核對授權、呼叫方式與原生紀錄格式。`review/artifacts.py` 直接讀取原生檔案，最容易受影響。
3. 以新版本跑全部測試，並更新 README 的版本表。

### 增加引擎

- 在 `ENGINES` 登記版本，並新增 `engines/<名稱>_adapter.py`，提供 `run(root, settings, tasks, project, limits, lessons=())`。完成時回傳 `"complete"`。
- 在 `review/artifacts.py` 加入讀取候選與 Lesson 的函式。目前該檔案與 `cli.py` 都有依引擎名稱判斷的分支，需要一併修改。

## 結束代碼

| 命令 | 0 | 1 | 2 |
| --- | --- | --- | --- |
| `run` | `complete`、`draft` 或 `stopped`，且原始專案沒有改變 | `failed`、`incomplete`，或原始專案有改變 | 設定或輸入有誤 |
| `evaluate` | 評估跑完 | 費用用完，沒有跑完 | 不符合執行條件 |

`evaluate` 跑完但候選未通過時，結束代碼仍是 0。自動化流程要讀報告的 `acceptance.status`。

## 建置

```sh
uv build --wheel
```

wheel 只包含 `agent_auto_tuning/` 與帳務範例，不含引擎、`examples/` 與 `tests/`。發布前在另一個虛擬環境安裝 wheel，依 README 的快速開始跑完兩套引擎。

版本號在 `pyproject.toml`，目前仍是 0.1.1。功能已和先前的 0.1.1 試用包不同，下次發布要使用新版本號。

## 提交

- 從 `origin/main` 建立自己的分支與 worktree。
- PR 說明改了什麼、測試結果、略過的項目與未驗證的部分，並用 `Refs` 連到對應的 Issue。
- 合併由專案負責人決定。
- 不提交執行目錄、真實案例、資料集、金鑰或本機路徑。
- 使用付費模型前，先取得專案負責人同意，並設定 `budget` 與 `readable_paths`。
