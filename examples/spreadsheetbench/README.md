# SpreadsheetBench｜用公開試算表題目當調校對象

以 [SpreadsheetBench Verified](https://github.com/RUCKBReasoning/SpreadsheetBench) 的真實 Excel 問題測試 Harness²。每題呼叫模型一次，不給工具。模型回傳一段 Python，由固定程式套用到活頁簿後評分。預設使用假模型，不產生費用。

## 準備

需要 Docker 與 macOS 或 Linux。資料集採 CC BY-SA 4.0，不放在這個 repository，請下載到 repository 以外的位置。

```sh
python3.12 examples/spreadsheetbench/download.py --directory /path/to/data
config=$(python3.12 examples/spreadsheetbench/prepare.py --engine-source /path/to/harness2 \
  --dataset /path/to/data/spreadsheetbench_verified_400 --directory ./spreadsheet-run)
python3.12 examples/spreadsheetbench/screen.py --config "$config"
```

- `download.py` 下載固定版本的資料集與官方評分程式，核對 SHA-256，再建立容器映像。
- `prepare.py` 依 `split.json` 產生設定檔，分為訓練 3 題、驗證 20 題、保留 40 題，並排除 31 題評分不可靠的題目。
- `screen.py` 讓原版 Harness 把驗證題各做一次，回報失敗率、費用與是否達到開始條件（預設 30%）。不啟動引擎或 editor。需要先安裝 SDK。有題目無法判定或費用用完時，不下結論。

確定要調校後，再用同一份設定執行 `agent-tune run --engine harness2 --config "$config"`。假模型每題都答錯，只用來檢查流程。

## 可以調校的內容

`project/harness/systemprompt.md` 與 `project/harness/tool_descriptions/tool_guidance.md`。回覆格式寫在 `agent.py`，不開放調校。Agent 看到題目、答案位置與各工作表前 5 列。

## 執行與評分

- **隔離**　模型寫的程式在一次性容器內執行，沒有網路、金鑰或掛載的本機檔案，並限制記憶體、程序數與 60 秒。它不會和參考答案放在同一個容器。
- **評分**　先用 LibreOffice 重算公式，再用官方 `compare_workbooks` 比對答案位置，全部儲存格相符才算成功。程式出錯或沒有產生檔案算答錯，容器故障則算無法判定。
- **執行兩次**　Agent 先跑一次程式，讓錯誤留在 Trace。評分器再用同一段程式重跑一次。使用亂數或目前時間的程式，兩次結果可能不同。
- **讀取範圍**　editor 可以讀到所有題目的原始活頁簿，包括保留題，但讀不到題目文字與參考答案。

## 換成真實模型

**以下會使用付費模型。**

```sh
cli=$(readlink -f "$(command -v claude)")
python3.12 examples/spreadsheetbench/prepare.py --engine-source /path/to/harness2 \
  --dataset /path/to/data/spreadsheetbench_verified_400 --directory ./paid-run \
  --claude "$cli" --max-usd 2 --agent-usd 0.2 --editor-usd 0.3 \
  --readable "$(dirname "$(dirname "$cli")")" --readable ~/.claude.json --readable ~/Library/Keychains
```

2026-12-29 以 Claude Sonnet 5.6 測原版，20 題答錯 4 題（20%），費用依 API 定價約 US$0.30，沒有達到 30% 的開始條件。每題只跑一次，題數也少，失敗率仍有很大誤差。

## 測試

```sh
AGENT_TUNE_TEST_SPREADSHEET=1 AGENT_TUNE_TEST_HARNESS2=/path/to/harness2 \
python3.12 -m unittest tests.test_spreadsheetbench_example
```
