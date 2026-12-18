"""Run a command against two isolated copies of a local Agent workspace."""

import difflib
import hashlib
import json
import os
import shutil
import stat
import subprocess
import uuid
from pathlib import Path

HARNESS = "harness.json"
KNOWLEDGE = "knowledge"


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _manifest(root):
    """Describe workspace contents without following links to shared state."""
    entries = {}
    for path in sorted(root.rglob("*")):
        mode = path.lstat().st_mode
        name = path.relative_to(root).as_posix()
        if stat.S_ISDIR(mode):
            entries[name] = {"mode": stat.S_IMODE(mode)}
        elif stat.S_ISREG(mode):
            entries[name] = {
                "mode": stat.S_IMODE(mode),
                "sha256": _digest(path.read_bytes()),
            }
        else:
            raise ValueError(f"Workspace entry must be a regular file or directory: {path}")
    return entries


def _harness_info(data):
    config = json.loads(data)
    version = config.get("version") if isinstance(config, dict) else None
    if not isinstance(version, str) or not version.strip():
        raise ValueError("harness.json must contain a non-empty version string")
    return {"version": version, "sha256": _digest(data)}


def _trace_evidence(path, run_id, expected):
    """Confirm an Agent-reported load event against the input snapshot."""
    if not path.is_file():
        return "unconfirmed", None
    try:
        events = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    except (UnicodeError, ValueError):
        return "unconfirmed", None

    loads = [
        event for event in events
        if isinstance(event, dict)
        and event.get("event") == "harness_loaded"
        and event.get("run_id") == run_id
        and isinstance(event.get("step_id"), str)
        and event["step_id"]
        and isinstance(event.get("version"), str)
        and isinstance(event.get("sha256"), str)
    ]
    if len(loads) != 1:
        return "unconfirmed", None
    load = loads[0]
    matches = all(load[field] == value for field, value in expected.items())
    return ("confirmed" if matches else "mismatch"), load


def _execute(command, task_bytes, root, expected):
    run_id = uuid.uuid4().hex
    workspace = root / "workspace"
    shutil.copytree(root / "initial", workspace)

    stdout = root / "stdout.log"
    stderr = root / "stderr.log"
    trace = root / "trace.jsonl"
    env = dict(os.environ, AGENT_TUNE_RUN_ID=run_id, AGENT_TUNE_TRACE_PATH=str(trace))
    returncode = None
    status = "launch_error"
    with stdout.open("wb") as out, stderr.open("wb") as err:
        try:
            result = subprocess.run(
                command, cwd=workspace, env=env, input=task_bytes,
                stdout=out, stderr=err, check=False,
            )
        except OSError as exc:
            err.write(str(exc).encode("utf-8", errors="replace"))
        else:
            returncode = result.returncode
            status = "succeeded" if returncode == 0 else "failed"

    verification, evidence = _trace_evidence(trace, run_id, expected)
    return {
        "run_id": run_id,
        "status": status,
        "returncode": returncode,
        "expected_harness": expected,
        "harness_verification": verification,
        "harness_evidence": evidence,
        "workspace": "workspace",
        "initial_snapshot": "initial",
        "initial_knowledge": f"initial/{KNOWLEDGE}",
        "stdout": stdout.name,
        "stderr": stderr.name,
        "trace": trace.name if trace.is_file() else None,
    }


def run_experiment(command, task, source, candidate_harness, output_dir):
    """Return the path to a fresh experiment containing both runs and their diff."""
    if isinstance(command, str) or not command:
        raise ValueError("command must be a non-empty argument sequence")
    command = list(command)
    source = Path(source).resolve(strict=True)
    output_dir = Path(output_dir).resolve()
    if not source.is_dir():
        raise ValueError("source must be a directory")
    if output_dir == source or source in output_dir.parents:
        raise ValueError("output_dir must be outside the source workspace")

    before = _manifest(source)
    if not (source / KNOWLEDGE).is_dir():
        raise ValueError("source must contain a knowledge directory")
    baseline_bytes = (source / HARNESS).read_bytes()
    candidate_bytes = Path(candidate_harness).read_bytes()
    versions = {
        "baseline": _harness_info(baseline_bytes),
        "candidate": _harness_info(candidate_bytes),
    }
    if versions["baseline"]["version"] == versions["candidate"]["version"]:
        raise ValueError("baseline and candidate must have distinct version labels")
    task_bytes = json.dumps(task, ensure_ascii=False, allow_nan=False).encode("utf-8")

    experiment_id = uuid.uuid4().hex
    experiment = output_dir / experiment_id
    experiment.mkdir(parents=True)
    (experiment / "task.json").write_bytes(task_bytes)
    baseline = experiment / "baseline"
    candidate = experiment / "candidate"
    baseline_snapshot = baseline / "initial"
    shutil.copytree(source, baseline_snapshot)
    if (
        _manifest(baseline_snapshot) != before
        or (baseline_snapshot / HARNESS).read_bytes() != baseline_bytes
    ):
        raise ValueError("Source workspace changed while creating the baseline snapshot")
    shutil.copytree(baseline_snapshot, candidate / "initial")
    (candidate / "initial" / HARNESS).write_bytes(candidate_bytes)

    diff = difflib.unified_diff(
        baseline_bytes.decode("utf-8").splitlines(keepends=True),
        candidate_bytes.decode("utf-8").splitlines(keepends=True),
        fromfile=f"baseline/{HARNESS}",
        tofile=f"candidate/{HARNESS}",
    )
    # Standard unified diffs mark an unterminated input line explicitly.
    with (experiment / "candidate.diff").open("w", encoding="utf-8") as patch:
        for line in diff:
            patch.write(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")

    runs = {
        name: _execute(command, task_bytes, experiment / name, expected)
        for name, expected in versions.items()
    }
    source_preserved = before == _manifest(source)
    report = {
        "experiment_id": experiment_id,
        "command": command,
        "task": "task.json",
        "runs": runs,
        "source_preserved": source_preserved,
        "diff": "candidate.diff",
    }
    (experiment / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    return experiment
