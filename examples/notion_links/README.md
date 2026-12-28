# 真實模型範例｜Notion 連結轉換

用 Claude Code 執行 Agent 與 editor，把文件裡的 Notion 站內連結改成指向本地 `.md` 檔案的相對路徑。**執行會使用付費模型。** 需要 macOS、已登入的 Claude Code 與釘選版本的 Harness²。

```sh
cli=$(readlink -f "$(command -v claude)")
config=$(python3.12 examples/notion_links/prepare.py \
  --repo /path/to/docs-repo --engine-source /path/to/harness2 --directory ./trial \
  --page docs/path/to/page.md --claude "$cli" \
  --readable "$(dirname "$(dirname "$cli")")" --readable ~/.claude.json --readable ~/Library/Keychains \
  --max-usd 1.2 --agent-usd 0.2 --editor-usd 0.25)
agent-tune run --engine harness2 --config "$config"
```

- `prepare.py` 從現有文件還原輸入，把已對照的相對連結改回 Notion 網址。目前的檔案就是正確答案，存在 `expected.json`，執行中的 Agent 讀不到。
- `--agent-usd` 與 `--editor-usd` 是單次呼叫的限額，也用來預留費用。Claude Code 在每個回合後才檢查限額，因此單次可能超出。
- Agent 與 editor 只有讀取、搜尋和編輯檔案的工具，不能執行命令。
- `judge.py` 不使用模型。該轉的連結都轉對、其他連結與內容不變才算通過。
- 測試使用假的 Claude Code，不產生費用。
