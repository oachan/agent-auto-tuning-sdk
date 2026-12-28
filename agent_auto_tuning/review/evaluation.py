"""Compare reviewed Harness versions on a frozen, independent task set."""

import json
import math
import shutil
import uuid
from collections import Counter

from ..runtime.commands import (
    harness_evidence, invoke, load_json, loaded_files, read_text, reported_cost, response, sha256, write_json,
)
from ..runtime.history import task_digest
from ..runtime.limits import BudgetExceeded, Limits
from ..runtime.scope import changes
from ..runtime.workspace import workspace_manifest


def _prepare(root, report, candidate, name, workspace):
    initial = root / report["initial_project"]
    shutil.copytree(initial, workspace)
    target = candidate["target"]
    src = root / candidate["source"] if name == "candidate" else initial / target
    if target == "harness":
        installed = workspace / ".agent-tune-harness"
        shutil.copytree(src, installed)
        return installed / "systemprompt.md"
    installed = workspace / ".agent-tune-skill.md"
    shutil.copy2(src, installed)
    return installed


def _check_evidence_refs(refs, run_id, trace_jsonl):
    if not isinstance(refs, list):
        raise ValueError("evidence_refs must be an array")
    if not refs:
        return refs
    events = [json.loads(line) for line in trace_jsonl.splitlines() if line.strip()]
    steps = Counter(
        event["step_id"] for event in events
        if isinstance(event, dict) and event.get("run_id") == run_id
        and isinstance(event.get("step_id"), str)
    )
    for ref in refs:
        if (
            not isinstance(ref, dict) or ref.get("run_id") != run_id
            or not isinstance(ref.get("step_id"), str) or steps[ref["step_id"]] != 1
        ):
            raise ValueError("Evaluator evidence reference must identify one step in this execution")
    return refs


def _reference_verdict(output, expected, event):
    try:
        actual = json.loads(output)
    except ValueError:
        actual = None
    matched = [
        key for key, value in expected.items()
        if isinstance(actual, dict) and key in actual
        and json.dumps(actual[key], sort_keys=True) == json.dumps(value, sort_keys=True)
    ]
    correct = len(matched) == len(expected)
    return {
        "score": float(correct), "success": correct,
        "quality": {"matched_fields": matched, "expected_fields": list(expected)},
        "behavior": {"harness_loaded": True},
        "evidence_refs": [{"run_id": event["run_id"], "step_id": event["step_id"]}],
    }


def validate_references(tasks, references):
    missing = [task["id"] for task in tasks
               if not isinstance(references.get(task["id"]), dict) or not references[task["id"]]]
    if missing:
        raise ValueError("Expected JSON fields are required for holdout tasks: " + ", ".join(missing))


def _scored_case(root, report, candidate, name, task, folder, references, limits, changed):
    settings = report["settings"]
    workspace = folder / "workspace"
    harness = _prepare(root, report, candidate, name, workspace)
    expected = harness.read_bytes()
    run = invoke(
        settings["agent_command"], {**task, "harness_file": harness.relative_to(workspace).as_posix()},
        workspace, folder / "agent", name="agent_command", limits=limits, timeout=settings["timeout"],
    )
    version = harness_evidence(run, expected)
    value = {
        "run": run, "load": version, "agent_cost_usd": reported_cost(run["stdout"]),
        "evaluation": None, "score": None, "success": None,
    }
    if name == "candidate" and candidate["target"] == "harness":
        value["loaded_files"] = loaded_files(run, harness.parent, changed)
    if run["status"] != "succeeded":
        return {**value, "status": "execution_error"}
    if version["status"] != "confirmed":
        return {**value, "status": "harness_unverified"}

    trace_jsonl = read_text(run["trace"])
    output = read_text(run["stdout"])
    try:
        if settings.get("evaluation_command"):
            scorer_workspace = folder / "evaluation-workspace"
            scorer_workspace.mkdir()
            scoring = invoke(
                settings["evaluation_command"],
                {
                    "task": task, "output": output, "reference": references.get(task["id"]),
                    "execution": {
                        "run_id": run["run_id"], "harness_sha256": version["expected_sha256"],
                        "trace_jsonl": trace_jsonl,
                    },
                },
                scorer_workspace, folder / "scorer", name="evaluation_command", limits=limits,
                timeout=settings["timeout"],
            )
            value["evaluation"] = scoring
            verdict = response(scoring)
        else:
            verdict = _reference_verdict(output, references[task["id"]], version["event"])
            path = folder / "evaluation.json"
            write_json(path, verdict)
            value["evaluation"] = {"kind": "json-fields", "output": str(path)}
        score = verdict["score"]
        success = verdict.get("success")
        evidence_refs = _check_evidence_refs(verdict.get("evidence_refs", []), run["run_id"], trace_jsonl)
        if type(score) not in (int, float) or not math.isfinite(score):
            raise ValueError("A finite numeric score is required")
        if success is not None and type(success) is not bool:
            raise ValueError("success must be boolean or null")
    except (ValueError, RuntimeError, KeyError, TypeError, AttributeError) as exc:
        return {**value, "status": "evaluation_error", "error": str(exc)}
    return {
        **value, "status": "wrong_answer" if success is False else "scored",
        "score": score, "success": success,
        "feedback": verdict.get("feedback"),
        "quality": verdict.get("quality"), "behavior": verdict.get("behavior"),
        "evidence_refs": evidence_refs,
    }


def _rollup(cases):
    costs = [case["agent_cost_usd"] for case in cases if case["agent_cost_usd"] is not None]
    scores = [case["score"] for case in cases if case["score"] is not None]
    return {
        "cases": len(cases),
        "scored_cases": len(scores),
        "mean_score": sum(scores) / len(scores) if scores else None,
        "agent_seconds_per_case": sum(case["run"]["seconds"] for case in cases) / len(cases) if cases else None,
        "reported_cost_cases": len(costs),
        "agent_usd_per_case": sum(costs) / len(costs) if costs and len(costs) == len(cases) else None,
    }


def _optimization_cost(root, report):
    native = root / report["native"]
    executions = [run for path in native.rglob("execution.json")
                  if (run := load_json(path)).get("origin") != "historical"]
    costs = [reported_cost(run["stdout"]) for run in executions]
    observed = [cost for cost in costs if cost is not None]
    return {
        "command_calls": len(executions), "command_seconds": sum(run["seconds"] for run in executions),
        "reported_cost_calls": len(observed),
        "total_usd": sum(observed) if costs and len(costs) == len(observed) else None,
    }


def _changed_files(root, report, candidate):
    """List the files a candidate adds or modifies. A removed file leaves nothing to load."""
    if candidate["target"] != "harness":
        return []
    before, after = (
        workspace_manifest(path) for path in (root / report["initial_project"] / "harness", root / candidate["source"])
    )
    return [row["path"] for row in changes(before, after)
            if row["change"] != "removed" and "sha256" in after[row["path"]]]


def _load_coverage(cases, changed):
    """A changed file counts as used once a run loads it and no run reports different content."""
    files = {}
    for path in changed:
        states = [case["candidate"].get("loaded_files", {}).get(path, "unconfirmed") for case in cases]
        files[path] = {
            "status": "mismatch" if "mismatch" in states else "confirmed" if "confirmed" in states else "unconfirmed",
            "confirmed_runs": states.count("confirmed"), "runs": len(states),
        }
    unconfirmed = [path for path, row in files.items() if row["status"] != "confirmed"]
    return {"changed_files": files, "status": "unconfirmed" if unconfirmed else "confirmed", "unconfirmed": unconfirmed}


def evaluate(root, report, candidate, repeats=1):
    snapshot = root / "tasks.json"
    checksum = report.get("task_snapshot_sha256")
    if checksum and sha256(snapshot) != checksum:
        raise ValueError("Task snapshot changed since the experiment")
    tasks = load_json(snapshot)["holdout"]
    if not tasks:
        raise ValueError("Evaluation requires holdout tasks")
    if repeats < 1:
        raise ValueError("Evaluation repeats must be positive")
    reference_file = root / "evaluation-references.json"
    checksum = report.get("reference_snapshot_sha256")
    if checksum and sha256(reference_file) != checksum:
        raise ValueError("Private reference snapshot changed since the experiment")
    references = load_json(reference_file) if reference_file.is_file() else {}
    command = report["settings"].get("evaluation_command")
    if not command:
        validate_references(tasks, references)
    direction = report["settings"].get("evaluation_direction", "maximize")
    folder = root / "evaluations" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    cases = []
    limits = Limits(report["settings"], root)
    changed = _changed_files(root, report, candidate)
    stop_reason = None
    for repeat, task in ((repeat, task) for repeat in range(1, repeats + 1) for task in tasks):
        entry = {"task_id": task["id"], "repeat": repeat}
        try:
            for name in ("baseline", "candidate"):
                entry[name] = _scored_case(
                    root, report, candidate, name, task, folder / str(repeat) / task["id"] / name,
                    references, limits, changed,
                )
        except BudgetExceeded as exc:
            stop_reason = str(exc)
            break
        before, after = (entry[name]["score"] for name in ("baseline", "candidate"))
        delta = None if before is None or after is None else after - before
        if delta is not None and direction == "minimize":
            delta = -delta
        entry["improvement"] = delta
        entry["comparison"] = "unresolved" if delta is None else (
            "improved" if delta > 0 else "regressed" if delta < 0 else "unchanged"
        )
        cases.append(entry)

    paired = [case["improvement"] for case in cases if case["improvement"] is not None]
    result = {
        "schema": "agent-tune.evaluation.v1", "run_id": report["run_id"],
        "candidate_id": candidate["id"], "eval_id": folder.name, "repeats": repeats,
        "status": "incomplete" if stop_reason else "complete", "stop_reason": stop_reason,
        "planned_cases": repeats * len(tasks), "direction": direction, "cases": cases,
        "load_coverage": _load_coverage(cases, changed), "budget": limits.summary(),
        "benchmark_revision": task_digest(tasks),
        "private_reference_revision": sha256(reference_file) if reference_file.is_file() else None,
        "evaluator": {
            "command": command,
            "version": report["settings"].get("evaluation_version") if command else "json-fields-v1",
        },
        "paired_comparisons": len(paired),
        "improvement_range": [min(paired), max(paired)] if paired else None,
        "summary": {name: _rollup([case[name] for case in cases]) for name in ("baseline", "candidate")},
        "optimization": _optimization_cost(root, report),
    }
    path = folder / "report.json"
    write_json(path, result)
    return path
