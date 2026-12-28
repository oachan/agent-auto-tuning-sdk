"""Rebuild Notion-linked inputs from a mirrored docs repository and write a trial configuration.

The original exports are not kept in the repository, so inputs are reconstructed: every relative link to
a mirrored page goes back to its Notion address. The current file is the expected result.
"""

import argparse
import json
import posixpath
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
LINK = re.compile(r"(\]\()([^)\s]+)(\))")


def rebuild(text, path, ids):
    count = 0

    def swap(match):
        nonlocal count
        link = match[2]
        if re.match(r"[a-z]+:|#", link) or "#" in link:
            return match[0]
        page = ids.get(posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(link))))
        if page is None:
            return match[0]
        count += 1
        return f"{match[1]}https://app.notion.com/p/{page}{match[3]}"
    return LINK.sub(swap, text), count


def pages(repo):
    """List pages up to 6,000 characters with at least three convertible links and no leftovers."""
    entries = json.loads((repo / ".notion-mirror-map.json").read_text(encoding="utf-8"))["entries"]
    ids = {row["path"]: page for page, row in entries.items()}
    for path in sorted(ids):
        file = repo / path
        if not path.endswith(".md") or not file.is_file():
            continue
        text = file.read_text(encoding="utf-8")
        linked = re.findall(r"\]\(https://[^)\s]*notion[^)\s]*?([0-9a-f]{32})", text)
        if any(page in entries and page != ids[path] for page in linked):
            continue
        source, count = rebuild(text, path, ids)
        if len(text) <= 6000 and count >= 3:
            yield {"path": path, "source": source, "expected": text, "links": count}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--engine-source", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--page", required=True, help="Repository path of the single training page")
    parser.add_argument("--claude", required=True, help="Claude Code executable")
    parser.add_argument("--readable", action="append", default=[], help="Extra path the CLI needs to read")
    parser.add_argument("--ledger", type=Path, help="Usage file shared with earlier runs of the same round")
    parser.add_argument("--max-usd", type=float, required=True)
    parser.add_argument("--agent-usd", type=float, required=True, help="Limit of one Agent session")
    parser.add_argument("--editor-usd", type=float, required=True, help="Limit of one editor session")
    parser.add_argument("--model", default="claude-sonnet-5-6")
    args = parser.parse_args()
    page = next((row for row in pages(args.repo) if row["path"] == args.page), None)
    if page is None:
        raise SystemExit("The page is not eligible")
    directory = args.directory.resolve()
    directory.mkdir(parents=True)
    shutil.copytree(HERE / "project", directory / "project")
    # Titles and old paths are left out: reading the full file once costs more than the conversion itself.
    entries = json.loads((args.repo / ".notion-mirror-map.json").read_text(encoding="utf-8"))["entries"]
    (directory / "project/notion-mirror-map.json").write_text(
        json.dumps({page: row["path"] for page, row in entries.items()}, ensure_ascii=False, indent=0) + "\n",
        encoding="utf-8",
    )
    task = {"id": "page-1", "instruction": "把這份從 Notion 匯出的頁面整理成可以放進 repository 的版本。",
            "input": {"path": page["path"], "page": page["source"]}}
    for name, value in (
        ("tasks.json", {"train": [task], "validation": [], "holdout": []}),
        ("expected.json", {"page-1": {"page": page["expected"]}}),
        ("config.json", {
            "engine_source": str(args.engine_source.resolve()), "project": "project", "tasks": "tasks.json",
            "output_dir": "runs", "timeout": 600, "engine_options": {"k": 1, "mode": "sequential"},
            "agent_command": [sys.executable, str(HERE / "agent.py"), args.claude, args.model, str(args.agent_usd)],
            "editor_command": [sys.executable, str(HERE / "editor.py"), args.claude, args.model, str(args.editor_usd)],
            "budget": {"max_usd": args.max_usd, "estimates_usd": {
                "agent_command": args.agent_usd, "editor_command": args.editor_usd},
                **({"ledger": str(args.ledger.resolve())} if args.ledger else {})},
            "readable_paths": [str(HERE), *args.readable],
        }),
    ):
        (directory / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(directory / "config.json")


if __name__ == "__main__":
    main()
