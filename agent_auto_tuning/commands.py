"""JSON command transport and per-invocation artifacts."""

import hashlib
import json
import os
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


def invoke(command, payload, workspace, artifacts, *, timeout=120):
    """Send JSON on stdin and journal the command, output, Trace and termination."""
    artifacts.mkdir(parents=True, exist_ok=False)
    run_id = uuid.uuid4().hex
    trace = artifacts / "trace.jsonl"
    write_json(artifacts / "input.json", payload)
    stdout = artifacts / "stdout"
    stderr = artifacts / "stderr"
    env = dict(os.environ, AGENT_TUNE_RUN_ID=run_id, AGENT_TUNE_TRACE_PATH=str(trace))
    start = time.monotonic()
    exit_code = None
    with stdout.open("wb") as out, stderr.open("wb") as err:
        try:
            result = subprocess.run(
                command, cwd=workspace, env=env, input=json.dumps(payload).encode(),
                stdout=out, stderr=err, check=False, timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            status = "timeout"
        except OSError as exc:
            status = "launch_error"
            err.write(str(exc).encode())
        else:
            exit_code = result.returncode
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
    }
    write_json(artifacts / "execution.json", record)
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
