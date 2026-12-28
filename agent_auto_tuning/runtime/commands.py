"""JSON command transport and per-invocation artifacts."""

import hashlib
import json
import math
import os
import signal
import subprocess
import time
import uuid
from pathlib import Path


def read_text(path):
    return Path(path).read_text(encoding="utf-8")


def load_json(path):
    return json.loads(read_text(path))


def write_json(path, value):
    Path(path).write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def reported_cost(path):
    """Read usage.cost_usd from a command's JSON output, or None when it is unknown."""
    try:
        value = load_json(path).get("usage", {}).get("cost_usd")
    except (AttributeError, OSError, ValueError):
        return None
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def _communicate(command, payload, workspace, env, out, err, timeout):
    """Run in a new process group so a timeout also stops the command's children."""
    process = subprocess.Popen(
        command, cwd=workspace, env=env, stdin=subprocess.PIPE, stdout=out, stderr=err,
        start_new_session=True,
    )
    try:
        process.communicate(json.dumps(payload).encode(), timeout=timeout)
    except BaseException:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
        raise
    return process.returncode


def invoke(command, payload, workspace, artifacts, *, name, limits, timeout=120):
    """Send JSON on stdin and journal the command, output, Trace and termination.

    `name` is the configured command, such as agent_command. `limits` checks the budget before
    launch and sets the environment and readable files.
    """
    call = limits.reserve(name)
    artifacts.mkdir(parents=True, exist_ok=False)
    run_id = uuid.uuid4().hex
    trace = artifacts / "trace.jsonl"
    write_json(artifacts / "input.json", payload)
    stdout = artifacts / "stdout"
    stderr = artifacts / "stderr"
    launched, extra = limits.confine(name, command, workspace, artifacts)
    env = {**limits.environment(), **extra,
           "AGENT_TUNE_RUN_ID": run_id, "AGENT_TUNE_TRACE_PATH": str(trace.resolve())}
    start = time.monotonic()
    exit_code = None
    with stdout.open("wb") as out, stderr.open("wb") as err:
        try:
            exit_code = _communicate(launched, payload, workspace, env, out, err, timeout)
        except subprocess.TimeoutExpired:
            status = "timeout"
        except OSError as exc:
            status = "launch_error"
            err.write(str(exc).encode())
        else:
            status = "failed" if exit_code else "succeeded"
    record = {
        "run_id": run_id,
        "command": command,
        "workspace": str(workspace),
        "input": str(artifacts / "input.json"),
        "status": status,
        "returncode": exit_code,
        "seconds": time.monotonic() - start,
        "stdout": str(stdout),
        "stderr": str(stderr),
        "trace": str(trace) if trace.is_file() else None,
        "read_access": "limited" if launched is not command else "unrestricted",
    }
    write_json(artifacts / "execution.json", record)
    limits.settle(call, reported_cost(stdout), status == "succeeded")
    return record


def response(record):
    if record["status"] != "succeeded":
        raise RuntimeError(f"Command {record['status']}. See {record['stderr']}")
    return load_json(record["stdout"])


def harness_evidence(record, expected_bytes):
    """Match one reported load to the execution ID and snapshotted file hash."""
    expected = hashlib.sha256(expected_bytes).hexdigest()
    selected = None
    if record["trace"]:
        try:
            events = [json.loads(line) for line in read_text(record["trace"]).splitlines() if line]
            matches = [
                event for event in events
                if isinstance(event, dict)
                and event.get("event") == "harness_loaded"
                and event.get("run_id") == record["run_id"]
                and isinstance(event.get("step_id"), str)
                and event["step_id"]
                and isinstance(event.get("sha256"), str)
            ]
            if len(matches) == 1:
                selected = matches[0]
        except (OSError, ValueError):
            pass
    status = "unconfirmed" if selected is None else (
        "confirmed" if selected["sha256"] == expected else "mismatch"
    )
    return {"status": status, "expected_sha256": expected, "event": selected}


def loaded_files(record, harness, paths):
    """Report whether the Agent's Trace shows each Harness file being loaded with its exact content."""
    events = []
    if record["trace"]:
        try:
            events = [json.loads(line) for line in read_text(record["trace"]).splitlines() if line.strip()]
        except (OSError, ValueError):
            pass
    result = {}
    for path in paths:
        expected = sha256(Path(harness) / path)
        seen = {
            event["sha256"] for event in events
            if isinstance(event, dict) and event.get("run_id") == record["run_id"]
            and isinstance(event.get("step_id"), str) and event["step_id"]
            and isinstance(event.get("sha256"), str)
            and (event.get("event") == "harness_file_loaded" and event.get("path") == path
                 or event.get("event") == "harness_loaded" and path == "systemprompt.md")
        }
        result[path] = "unconfirmed" if not seen else "confirmed" if seen == {expected} else "mismatch"
    return result
