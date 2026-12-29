"""Run one confined Claude Code session and turn its event stream into SDK evidence."""

import hashlib
import json
import os
import subprocess
from pathlib import Path

TOOLS = "Read,Edit,Write,Glob,Grep"


def session(cli, model, budget, prompt, system, tools=TOOLS):
    """Return (result, usage, events). Tools cannot run commands or leave the working directory."""
    command = [
        cli, "-p", "--model", model, "--effort", "medium", "--output-format", "stream-json", "--verbose",
        "--restricted", "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
        "--permission-mode", "acceptEdits", "--tools", tools, "--allowedTools", tools,
        "--max-budget-usd", str(budget), "--system-prompt", system,
    ]
    # Sessions are short, so the cheaper five-minute cache is enough.
    # Claude Code keeps temporary files outside TMPDIR by default, which the read limits block.
    env = {**os.environ, "CLAUDE_CODE_TMPDIR": os.environ.get("TMPDIR", "/tmp"),
           "FORCE_PROMPT_CACHING_5M": "1"}
    done = subprocess.run(command, input=prompt, text=True, capture_output=True, check=False, env=env)
    events = []
    for line in done.stdout.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    result = next((event for event in reversed(events) if event.get("type") == "result"), None)
    if result is None:
        raise SystemExit(f"Claude Code returned no result (exit {done.returncode}): {done.stderr[-2000:]}")
    usage = {
        "cost_usd": result.get("total_cost_usd"), "turns": result.get("num_turns"),
        "tokens": result.get("usage"), "models": result.get("modelUsage"),
        "subtype": result.get("subtype"), "api_ms": result.get("duration_api_ms"),
    }
    return result, usage, events


def _blocks(event):
    content = (event.get("message") or {}).get("content")
    return content if isinstance(content, list) else []


def _short(value, limit=1500):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + f" ... ({len(text)} characters)"


def write_trace(events, harness, always_on):
    """Record loaded Harness files first, then the session steps for the editor to review."""
    run_id = os.environ["AGENT_TUNE_RUN_ID"]
    rows = []

    def add(event, **fields):
        rows.append({"event": event, "run_id": run_id, "step_id": f"s{len(rows)}", **fields})

    def loaded(path):
        digest = hashlib.sha256((harness / path).read_bytes()).hexdigest()
        if path == "systemprompt.md":
            add("harness_loaded", sha256=digest)
        else:
            add("harness_file_loaded", path=path, sha256=digest)

    for path in always_on:
        loaded(path)
    reads = {}
    for event in events:
        for block in _blocks(event):
            if block.get("type") == "text" and block.get("text"):
                add("message", text=_short(block["text"]))
            elif block.get("type") == "tool_use":
                add("tool_call", tool=block["name"], input=_short(block.get("input")))
                if block["name"] == "Read":
                    reads[block["id"]] = block.get("input", {}).get("file_path", "")
            elif block.get("type") == "tool_result":
                add("tool_result", error=bool(block.get("is_error")), output=_short(block.get("content")))
                file = Path(reads.get(block.get("tool_use_id"), "") or ".").resolve()
                if not block.get("is_error") and file.is_file() and harness.resolve() in file.parents:
                    loaded(file.relative_to(harness.resolve()).as_posix())
    Path(os.environ["AGENT_TUNE_TRACE_PATH"]).write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8",
    )


def finish(answer, usage, result):
    """Print the answer with its usage. A failed session still reports what it spent."""
    print(json.dumps({**answer, "usage": usage}, ensure_ascii=False))
    raise SystemExit(1 if result.get("is_error") else 0)
