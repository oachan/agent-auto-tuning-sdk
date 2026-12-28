"""Spending cap, environment allowlist and read access for tuning commands."""

import fcntl
import json
import math
import os
import shutil
import sys
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

COMMANDS = ("agent_command", "editor_command", "selection_command", "evaluation_command")
# Model-driven commands. Scorers receive private references and stay user-controlled code.
CONFINED = ("agent_command", "editor_command")
BASE_ENV = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR",
            "SSL_CERT_FILE", "SSL_CERT_DIR")
# Personal and temporary files. System libraries outside these roots stay readable.
PRIVATE_ROOTS = ("/Users", "/Volumes", "/private/tmp", "/private/var/folders")
SANDBOX = "/usr/bin/sandbox-exec"


class BudgetExceeded(Exception):
    """The next call could pass the cap, or its cost cannot be established."""


def _amount(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def validate_limits(settings, base):
    """Check limit settings and resolve their paths against the config directory."""
    budget = settings.get("budget")
    if budget is not None:
        if not isinstance(budget, dict) or not _amount(budget.get("max_usd")):
            raise ValueError("budget.max_usd must be a non-negative number")
        estimates = budget.get("estimates_usd")
        if not isinstance(estimates, dict) or set(estimates) - set(COMMANDS):
            raise ValueError(f"budget.estimates_usd must map command names: {', '.join(COMMANDS)}")
        for name in COMMANDS:
            if name in settings and not _amount(estimates.get(name)):
                raise ValueError(f"budget.estimates_usd.{name} is required. Use 0 only for commands without model costs")
        if "ledger" in budget:
            if not isinstance(budget["ledger"], str) or not budget["ledger"]:
                raise ValueError("budget.ledger must be a file path")
            budget["ledger"] = str((base / budget["ledger"]).resolve())
            if Path(settings["project"]) in Path(budget["ledger"]).parents:
                raise ValueError("budget.ledger must be outside the source project")
    names = settings.get("env", [])
    if not isinstance(names, list) or not all(isinstance(name, str) and name for name in names):
        raise ValueError("env must list environment variable names")
    missing = [name for name in names if name not in os.environ]
    if missing:
        raise ValueError(f"Environment variables are not set: {', '.join(missing)}")
    if "readable_paths" in settings:
        paths = settings["readable_paths"]
        if not isinstance(paths, list) or not all(isinstance(path, str) and path for path in paths):
            raise ValueError("readable_paths must list file or directory paths")
        if not Path(SANDBOX).is_file():
            raise ValueError("readable_paths needs macOS sandbox-exec, which is unavailable here")
        resolved = [(base / Path(path).expanduser()).resolve(strict=True) for path in paths]
        secrets = [Path(settings[name]) for name in ("tasks", "evaluation_references", "output_dir") if name in settings]
        for path in resolved:
            for secret in secrets:
                if path == secret or path in secret.parents or secret in path.parents:
                    raise ValueError(f"readable_paths would expose tasks, references or run output: {path}")
        settings["readable_paths"] = [str(path) for path in resolved]


def limit_warnings(settings):
    warnings = []
    if settings.get("budget") is None:
        warnings.append("no budget is set, so spending is not capped")
    if "readable_paths" not in settings:
        warnings.append("readable_paths is not set, so commands can read any file you can, including held-out tasks")
    return warnings


class Limits:
    """Apply one run's limits. Runs naming the same ledger share their spending total."""

    def __init__(self, settings, root):
        self.settings = settings
        self.root = Path(root).resolve()
        self.budget = settings.get("budget")
        self.ledger = Path((self.budget or {}).get("ledger") or self.root / "usage.jsonl")
        self.stopped = None
        self.unknown_calls = 0
        self.lock = threading.Lock()

    @contextmanager
    def _entries(self):
        """Hold the ledger exclusively across threads and processes."""
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with self.lock, self.ledger.open("a+", encoding="utf-8") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            file.seek(0)
            calls = {}
            for line in file:
                row = json.loads(line)
                calls.setdefault(row["id"], {}).update(row)

            def append(row):
                file.write(json.dumps(row) + "\n")
                file.flush()

            yield calls, append

    def reserve(self, name):
        """Hold the estimate before launch. An interrupted call keeps its reservation."""
        if self.budget is None:
            return None
        if self.stopped:
            raise BudgetExceeded(self.stopped)
        estimate = self.budget["estimates_usd"][name]
        with self._entries() as (calls, append):
            spent = sum(row["usd"] for row in calls.values())
            if spent + estimate > self.budget["max_usd"] + 1e-9:
                self.stopped = (
                    f"Budget stop before {name}: US${spent:.4f} used or reserved, next call estimated at "
                    f"US${estimate:.4f}, cap US${self.budget['max_usd']:.4f}"
                )
                raise BudgetExceeded(self.stopped)
            call = {"id": uuid.uuid4().hex, "run": self.root.name, "command": name,
                    "usd": estimate, "status": "reserved"}
            append(call)
        return call

    def settle(self, call, cost, succeeded):
        """Replace the estimate with the reported cost, or keep it when the cost is unknown."""
        if call is None:
            return
        free = call["usd"] == 0
        status = "reported" if cost is not None else "free" if free else "unknown"
        with self._entries() as (_, append):
            append({"id": call["id"], "usd": call["usd"] if cost is None else cost, "status": status})
        if status == "unknown":
            with self.lock:
                self.unknown_calls += 1
        if status == "unknown" and succeeded:
            self.stopped = f"Budget stop: {call['command']} succeeded without reporting usage.cost_usd"
            raise BudgetExceeded(self.stopped)

    def summary(self):
        if self.budget is None:
            return {"max_usd": None}
        with self._entries() as (calls, _):
            rows = list(calls.values())
        return {
            "max_usd": self.budget["max_usd"], "ledger": str(self.ledger),
            "used_usd": sum(row["usd"] for row in rows),
            "run_usd": sum(row["usd"] for row in rows if row["run"] == self.root.name),
            "calls": len(rows),
            "unknown_cost_calls": sum(row["status"] in ("unknown", "reserved") for row in rows),
            "stop_reason": self.stopped,
        }

    def environment(self):
        names = [*BASE_ENV, *self.settings.get("env", [])]
        return {name: os.environ[name] for name in names if name in os.environ}

    def confine(self, name, command, workspace, artifacts):
        """Limit file reads of model-driven commands to their workspace and declared paths."""
        if name not in CONFINED or "readable_paths" not in self.settings:
            return command, {}
        workspace, artifacts = Path(workspace).resolve(), Path(artifacts).resolve()
        scratch = artifacts / "tmp"
        scratch.mkdir()
        trace = artifacts / "trace.jsonl"
        program = shutil.which(command[0]) or command[0]
        # argv files are the user's own command, so they are readable without being listed.
        given = [Path(item) for item in (program, *command[1:]) if os.path.isabs(item) and Path(item).is_file()]
        readable = [workspace, scratch, trace, Path(sys.prefix), Path(sys.base_prefix),
                    *given, *map(Path, self.settings["readable_paths"])]
        output = Path(self.settings["output_dir"]).resolve()
        protected = [Path(self.settings[key]).resolve()
                     for key in ("project", "tasks", "evaluation_references") if key in self.settings]
        protected += [output, self.root, self.ledger]

        def rules(paths):
            unique = dict.fromkeys(str(form) for path in paths for form in (path, path.resolve()))
            return " ".join(f"(subpath {json.dumps(path, ensure_ascii=False)})" for path in unique)

        # Later rules win. File metadata stays visible so paths can be resolved.
        profile = "\n".join((
            "(version 1)", "(allow default)",
            f"(deny file-read-data {rules(map(Path, PRIVATE_ROOTS))} {rules(protected)})",
            f"(allow file-read-data {rules(readable)})",
            f"(deny file-write* {rules(protected)})",
            f"(allow file-write* {rules([workspace, scratch, trace])})",
        ))
        return [SANDBOX, "-p", profile, *command], {"TMPDIR": str(scratch)}
