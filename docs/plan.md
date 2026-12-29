# Agent Auto-Tuning SDK 開發計畫

以 [實作意圖](intent.md) 與 [規格](spec.md) 為準。現有設計與限制見 [架構](architecture.md)，建置與測試方式見 [開發指南](development.md)。

狀態對照 `main` 的 `5cb6c31`（2026-12-30）。

## 目前狀態

調校流程已能從開跑檢查走到採用，兩套引擎都以假模型驗證過。還沒有用真實模型證明調校有效。

| 已合併 | 內容 |
| --- | --- |
| [PR 5](https://github.com/oachan/agent-auto-tuning-sdk/pull/5) | 費用與讀取限制、可修改範圍、用驗證題選候選、採用門檻 |
| [PR 6](https://github.com/oachan/agent-auto-tuning-sdk/pull/6) | 案例紀錄、原版在訓練題全對時停止 |
| [PR 7](https://github.com/oachan/agent-auto-tuning-sdk/pull/7)、[PR 8](https://github.com/oachan/agent-auto-tuning-sdk/pull/8) | 問答與 SpreadsheetBench 範例、原版失敗率抽測工具 |
| [PR 9](https://github.com/oachan/agent-auto-tuning-sdk/pull/9) | 載入由人指定、已審閱的經驗，可關閉以便比較 |

## 接下來的工作

依建議順序排列。標示「待同意」的項目，要專案負責人同意後才開工。

| 順序 | 工作 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| 1 | 選出原版失敗率達 30% 的任務 | 用固定條件抽測一般案例，每題都有判定，失敗率達 30% | 進行中。SpreadsheetBench 兩次抽測合計 97 題錯 15 題，約 15%（95% 信賴區間約 9% 到 24%），未達條件。接著測 LiveMathematicianBench |
| 2 | 在 SDK 檢查一般案例失敗率，見 [Issue 3](https://github.com/oachan/agent-auto-tuning-sdk/issues/3) | 合成案例 10 題錯 2 題時停止、錯 3 題時繼續，缺少一般案例時說明原因 | 待同意 |
| 3 | 用真實模型完成一輪 Harness² 調校 | 費用在上限內，保留題得出 `passed` 或 `failed`，並記錄實際用量 | 等待第 1 項，付費執行另需同意 |
| 4 | 比較有無載入經驗的差別 | 相同題目、預算與模型，只切換是否載入經驗 | 載入功能已完成，等待第 3 項 |
| 5 | 串接 Trace Normalization SDK 與 Evaluation SDK | 用實際輸出走完匯入與 `evaluate`，核對任務、步驟、版本與缺漏欄位 | 尚未開始 |
| 6 | 發布新版本 | 更新版本號，在乾淨環境從 wheel 跑完兩套引擎 | 尚未開始 |

第 3 項未通過也是有效結果，須保留原版並記錄原因。

### 已決定

- **WikiSkill 保留原生流程。** 「不讓 editor 知道訓練題錯在哪裡」只適用於 Harness²。WikiSkill 的原生方法需要分數與對錯，隱藏後就不是原本的方法（2026-12-30）。

### 需要決定的事項

- **正式任務的驗收數值。** 選出任務後，再訂保留題數、最低改善題數、重跑次數與費用倍數。

### 尚未安排的改善

- 沒有 CI，測試只在本機執行。
- 中斷後不能續跑。
- `undetermined` 的重跑次數沒有上限。
- 採用後沒有還原命令，須手動改回備份。

## MVP 完成紀錄

以下保留第一版 MVP 的驗收紀錄。編號對應 [規格](spec.md)。

### 1. 驗證命令接入與工作目錄隔離

- [x] 選一個可重跑的 Agent 任務。用同一啟動指令在兩份工作目錄載入可辨識的基準及候選 Harness，確認版本證據能與執行識別碼、輸出位置和 Trace 關聯。再驗證缺少版本證據與命令失敗的情境。對應 `RUN-2`。
- [x] 保留基準、候選與各自的初始知識快照。比對實驗前後原始工作目錄內容，確認候選差異可供審閱。對應 `RUN-1`、`RUN-3`。

本機客服任務已用相同指令載入兩版 Harness，並驗證 Trace、快照、候選差異與重跑結果。另涵蓋版本證據缺失、誤讀固定設定、命令失敗及啟動失敗。

### 2. 驗證兩套原生流程與跨系統契約

- [x] 確認 Harness² 版本、自訂任務及 executor 接入方式。擷取 Propose → Probe → Compose、採用版本及反思產物，並確認外部評分在原生選擇之後執行。對應 `ENG-1`。
- [x] 選定 WikiSkill 實作與版本，核對授權、原生流程、Wiki 和 Skill 產物及驗證失敗的回復證據。對應 `ENG-2`。
- [x] 以本機帳務 Trace 和命令評估器驗證欄位映射。先打通主動實驗，再用歷史 JSONL 餵給 WikiSkill 的訓練階段。Harness² 此版本僅有新鮮探測入口，歷史資料可先產生待驗證的 Lesson 草稿。對應 `TRC-1`、`EVAL-1`。
- [ ] 取得 Trace Normalization SDK 的實際樣本與既有 Evaluation SDK 的可呼叫入口，驗證正式端到端映射。工作區及 Notion 目前只查到設計。對應 `TRC-1`、`EVAL-1`。

完成條件為兩套引擎各有可重現的接入紀錄，未支援的能力與可追溯粒度有證據可查。

### 3. 打通 CLI、實驗紀錄與 Lesson 讀取

- [x] 實作 Experiment Manager 與兩套 Engine Adapter，將引擎設定、任務順序、知識快照、預算與產物連回 `run_id`，並從同一套 CLI 啟動完整原生流程。對應 `CLI-1`、`RUN-1`、`ENG-1`、`ENG-2`。
- [x] 串接 Trace Adapter 與 Lesson 查詢及匯出，保留原生產物參照。以至少兩輪實驗驗證來源與後續使用的關聯，並驗證僅有知識庫快照時的顯示。對應 `TRC-1`、`LES-1`、`LES-2`。

完成條件為可從 CLI 把至少一條 Lesson 查回原始執行證據及候選修改，並能查看下一輪的引用證據或追溯狀態。

### 4. 串接共同評估與人工採用

- [x] 使用固定的 Agent、模型、工具、任務順序與初始版本，以未參與優化的共同任務重跑基準與候選。檢查逐任務改善、退化、錯誤分類、成本、延遲及重跑波動。對應 `EVAL-1`。
- [x] 完成 `diff`、`evaluate` 與 `apply` 的審閱流程，驗證保留未採用候選與明確採用候選兩種情境。以兩套引擎重跑 MVP 端到端驗收。對應 `RUN-3`、`EVAL-1`、`CLI-1`。
- [ ] 以正式 Evaluation SDK 實際呼叫 `evaluate`，驗證其品質、行為及逐任務證據的映射。對應 `EVAL-1`。

先以基準與候選對照檢查 Harness 整體改善。後續以空白及既有經驗庫比較跨任務累積的收益，再視引擎能力決定是否做單條 Lesson 消融。

### 獨立產品驗收

- [x] 從安裝後的 CLI 取得釘選引擎，初始化可編輯的本機範例，並在執行前檢查設定。
- [x] 以同一套 CLI 跑完兩套引擎。可查詢 Lesson、列出候選版本、查看差異，以及用內建評估器跑保留集。
- [x] 保留以外部命令評估、自訂 Agent 和編輯器、匯入歷史 JSONL 與明確採用候選的介面。
