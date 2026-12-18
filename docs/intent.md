# Agent Auto-Tuning SDK 實作意圖

## 要解決的問題

Agent 執行後留下 Trace、引擎產物和評估結果，開發者需要沿著這些證據回答三個問題：Agent 哪些行為值得改善或重用、引擎學到的 Lesson 如何影響下一輪的 Harness、候選版本在哪些任務有改善或退化，以及成本增加多少。

## 預期成果

- 開發者沿用既有 Agent 啟動指令，從同一套 `agent-tune` CLI 選擇 Harness² 或 WikiSkill，執行各自完整的原生 Evolution Loop。
- 開發者可從 Lesson 查回來源 run、Trace 步驟與候選修改，也可檢查後續 run 是否引用該 Lesson。
- 開發者可審閱基準與候選的品質、退化、成本、延遲與修改差異，再決定是否採用。實驗使用隔離的工作目錄與知識快照。

## 本輪取捨

- Agent 以命令接入。各引擎決定能修改的 Harness 元件、學習流程與儲存格式。SDK 提供共用的 Lesson 查詢、匯出及證據追溯。
- 學習來源涵蓋歷史 Trace 與可重跑的主動實驗。只有歷史 Trace 時，輸出候選 Lesson 與證據，將改善成效留待可重跑時驗證。
- 整體候選的評估結果支持對該次修改的判斷。單條 Lesson 的貢獻須在引擎支援時，以保留和移除該 Lesson 的對照實驗驗證。
- 統一 Lesson 底層儲存與自行實作 Lesson 提取、整併、檢索及驗證，留待原生方法整合與評估完成後再決定。

## 來源與後續文件

- [Notion 設計規格](https://app.notion.com/p/4393fec3cd3781c09fcecbf9a8e44f23)
- [Evaluation SDK 設計](https://app.notion.com/p/3e93fec3cd3781fc9e01d2b6abff5150) · [本機 Agent Eval 技術設計](../../agent-eval/technical-design.md)
- [規格與驗收](spec.md) · [實作計畫](plan.md)
