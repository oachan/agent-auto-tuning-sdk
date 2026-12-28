"""Allowlist of Harness files that a candidate may change. Program files are never allowed."""

import json
import re
import shutil
import stat

from .workspace import workspace_manifest

_NAME = r"[a-z0-9][a-z0-9_-]*"
EDITABLE = re.compile(
    r"systemprompt\.md|guardrails\.md|LongTermMEMORY\.md|tool_descriptions/tool_guidance\.md"
    rf"|skills/{_NAME}/SKILL\.md|sub_agents/{_NAME}/AGENT\.md"
)


class ScopeViolation(ValueError):
    def __init__(self, violations):
        self.violations = violations
        super().__init__("Only instructions and tool guidance may change. Rejected: " + ", ".join(
            f"{row['path']} ({row['change']})" for row in violations
        ))


def is_editable(path):
    return bool(EDITABLE.fullmatch(path))


def changes(before, after):
    """List differing entries of two path mappings."""
    return [
        {"path": path, "change": "added" if path not in before else "removed" if path not in after else "modified"}
        for path in sorted(before.keys() | after.keys()) if before.get(path) != after.get(path)
    ]


def check_tree(before, after):
    """Check native path-to-text trees."""
    rejected = [row for row in changes(before, after) if not is_editable(row["path"])]
    if rejected:
        raise ScopeViolation(rejected)


def check_directory(before, after):
    """Check two Harness directories on disk and return the permitted file changes."""
    left, right = workspace_manifest(before), workspace_manifest(after)
    accepted, rejected = [], []
    for row in changes(left, right):
        old, new = left.get(row["path"]), right.get(row["path"])
        entries = [entry for entry in (old, new) if entry]
        if all("sha256" not in entry for entry in entries):
            # Directories only matter through their files, which are listed on their own.
            if len(entries) == 1:
                continue
            rejected.append({**row, "change": "mode changed"})
        elif not is_editable(row["path"]) or any("sha256" not in entry for entry in entries):
            rejected.append(row)
        elif new and (new["mode"] != old["mode"] if old else new["mode"] & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)):
            rejected.append({**row, "change": "mode changed"})
        else:
            accepted.append(row)
    if rejected:
        raise ScopeViolation(rejected)
    return accepted


def assemble(original, native_before, native_after, destination):
    """Copy the original Harness and carry over only the permitted native changes.

    Native trees drop files the engine does not know and add placeholder files, so using one
    directly would change more of the project than the candidate proposed.
    """
    accepted = check_directory(native_before, native_after)
    shutil.copytree(original, destination)
    for row in accepted:
        target = destination / row["path"]
        if row["change"] == "removed":
            target.unlink(missing_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(native_after / row["path"], target)
    check_directory(original, destination)
    return destination


def record_rejection(path, checkpoint, candidate, violations):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(
            {"checkpoint": checkpoint, "candidate": candidate, "violations": violations}, ensure_ascii=False,
        ) + "\n")
