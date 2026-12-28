"""Read normalized historical JSONL without losing external source references."""

import hashlib
import json
import shutil

from .commands import invoke, read_text, response, write_json


def task_digest(task):
    return hashlib.sha256(
        json.dumps(task, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    ).hexdigest()


def load_history(path, training):
    by_id = {task["id"]: task for task in training}
    records = {}
    run_ids = set()
    provider = None
    for row_number, line in enumerate(read_text(path).splitlines(), 1):
        if not line.strip():
            continue
        record = json.loads(line)
        if not isinstance(record, dict):
            raise ValueError(f"Historical Trace row {row_number} must be an object")
        key = record.get("task_id")
        trace = record.get("events")
        source = record.get("source")
        run_id = record.get("run_id")
        harness = record.get("harness_sha256")
        if (
            not isinstance(key, str) or key not in by_id or key in records
            or record.get("task_sha256") != task_digest(by_id[key])
            or not isinstance(run_id, str) or not run_id or run_id in run_ids
            or not isinstance(harness, str)
            or not isinstance(record.get("stdout"), str)
            or not isinstance(source, dict)
            or any(not isinstance(source.get(field), str) or not source[field].strip()
                   for field in ("provider", "ref"))
            or not isinstance(trace, list) or not trace
            or any(not isinstance(event, dict) or event.get("run_id") != run_id
                   or not isinstance(event.get("step_id"), str) or not event["step_id"]
                   for event in trace)
        ):
            raise ValueError(f"Invalid or mismatched historical Trace at row {row_number}")
        if provider is not None and provider != source["provider"]:
            raise ValueError(f"Historical Trace row {row_number} uses a different source provider")
        provider = source["provider"]
        if len({event["step_id"] for event in trace}) != len(trace):
            raise ValueError(f"Historical Trace row {row_number} contains duplicate step IDs")
        loads = [event for event in trace if event.get("event") == "harness_loaded"]
        if len(loads) != 1 or loads[0].get("sha256") != harness:
            raise ValueError(f"Historical Harness evidence does not match at row {row_number}")
        records[key] = record
        run_ids.add(run_id)
    if not records:
        raise ValueError("Historical Trace file has no records")
    return records


def materialize_history(record, expected, folder):
    if expected != record["harness_sha256"]:
        raise ValueError("Historical Trace must match this round's retained Skill version")
    folder.mkdir(parents=True, exist_ok=False)
    stdout = folder / "stdout"
    stdout.write_text(record["stdout"], encoding="utf-8")
    trace = folder / "trace.jsonl"
    trace.write_text(
        "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in record["events"]),
        encoding="utf-8",
    )
    execution = {
        "run_id": record["run_id"], "status": "succeeded", "stdout": str(stdout),
        "trace": str(trace), "seconds": 0, "origin": "historical",
        "source": record["source"],
    }
    write_json(folder / "execution.json", execution)
    return execution


def draft_lessons(root, settings, history, project, limits):
    """Review imported evidence when fresh validation runs cannot be performed."""
    workspace = root / "workspace"
    shutil.copytree(project, workspace)
    evidence = []
    training_records = []
    for record in history.values():
        execution = materialize_history(record, record["harness_sha256"], root / record["task_id"])
        source_id = record["run_id"]
        training_records.append({
            "source_id": source_id, "task_id": record["task_id"],
            "output_text": record["stdout"], "trace_text": read_text(execution["trace"]),
        })
        evidence.append({
            "run_id": source_id, "trace": str(execution["trace"]),
            "source": record["source"], "steps": [event["step_id"] for event in record["events"]],
        })
    result = response(invoke(
        settings["editor_command"],
        {"role": "maintainer", "context": {"training_records": training_records, "historical_only": True}},
        workspace, root / "editor", name="editor_command", limits=limits, timeout=settings["timeout"],
    ))
    allowed = {row["run_id"] for row in evidence}
    for pattern in result["patterns"]:
        if not pattern.get("name") or not pattern.get("content") or not pattern.get("sources"):
            raise ValueError("Historical draft requires a name, content and source run IDs")
        if set(pattern["sources"]) - allowed:
            raise ValueError("Historical draft cites a run outside the supplied Trace")
    write_json(root / "historical-draft.json", {"drafts": result["patterns"], "evidence": evidence})
    return "draft"
