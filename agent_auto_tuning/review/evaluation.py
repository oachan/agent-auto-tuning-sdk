"""Compare reviewed Harness versions on a frozen, independent task set."""

import json
import math
import shutil
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from ..runtime.commands import (
    harness_evidence, invoke, load_json, loaded_files, read_text, reported_cost, response, sha256, write_json,
)
from ..runtime.history import task_digest
from ..runtime.limits import BudgetExceeded, Limits
from ..runtime.scope import changes
from ..runtime.workspace import workspace_manifest
from .acceptance import PASSED, UNDETERMINED, judge_holdout, judge_manual_rule
from .artifacts import fingerprint


def initial_source(root, report, target):
    return root / report["initial_project"] / target


def _prepare(root, report, src, target, workspace):
    shutil.copytree(root / report["initial_project"], workspace)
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


def validate_references(tasks, references, split="holdout"):
    missing = [task["id"] for task in tasks
               if not isinstance(references.get(task["id"]), dict) or not references[task["id"]]]
    if missing:
        raise ValueError(f"Expected JSON fields are required for {split} tasks: " + ", ".join(missing))


def scored_case(root, report, source, target, task, folder, references, limits, changed=()):
    """Run one Harness version on one task and score it."""
    settings = report["settings"]
    workspace = folder / "workspace"
    harness = _prepare(root, report, source, target, workspace)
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
    if changed:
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
    folders = (root / "start-check", root / report["native"], root / "selection")
    executions = [run for folder in folders for path in folder.rglob("execution.json")
                  if (run := load_json(path)).get("origin") != "historical"]
    costs = [reported_cost(run["stdout"]) for run in executions]
    observed = [cost for cost in costs if cost is not None]
    return {
        "command_calls": len(executions), "command_seconds": sum(run["seconds"] for run in executions),
        "reported_cost_calls": len(observed),
        "total_usd": sum(observed) if costs and len(costs) == len(observed) else None,
    }


def _changed_files(root, report, source, target):
    """List the files a Harness version adds or modifies. A removed file leaves nothing to load."""
    if target != "harness":
        return []
    before, after = (workspace_manifest(path) for path in (initial_source(root, report, target), source))
    return [row["path"] for row in changes(before, after)
            if row["change"] != "removed" and "sha256" in after[row["path"]]]


def _load_coverage(cases, changed, name="candidate"):
    """A changed file counts as used once a run loads it and no run reports different content."""
    files = {}
    for path in changed:
        states = [case[name].get("loaded_files", {}).get(path, "unconfirmed") for case in cases]
        files[path] = {
            "status": "mismatch" if "mismatch" in states else "confirmed" if "confirmed" in states else "unconfirmed",
            "confirmed_runs": states.count("confirmed"), "runs": len(states),
        }
    unconfirmed = [path for path, row in files.items() if row["status"] != "confirmed"]
    return {"changed_files": files, "status": "unconfirmed" if unconfirmed else "confirmed", "unconfirmed": unconfirmed}


def _record_holdout_use(root, report, candidate, evaluation_id, tasks, purpose):
    """Log each use before it starts and count earlier uses of the same tasks by any run in this output folder."""
    path = Path(report["settings"].get("output_dir", root)) / "holdout-usage.jsonl"
    digest = task_digest(tasks)
    earlier = [json.loads(line) for line in read_text(path).splitlines()] if path.is_file() else []
    earlier = [row for row in earlier if row["holdout"] == digest]
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps({
            "time": datetime.now(UTC).isoformat(), "holdout": digest, "purpose": purpose,
            "run_id": report["run_id"], "candidate_id": candidate["id"], "evaluation_id": evaluation_id,
            "candidate_sha256": task_digest(fingerprint(root / candidate["source"])),
        }, ensure_ascii=False) + "\n")
    return {"earlier_uses": len(earlier), "earlier_runs": len({row["run_id"] for row in earlier} - {report["run_id"]})}


def _run_cases(order, sources, run_one):
    """Score every version on each task. A budget stop keeps the finished cases."""
    cases = []
    for repeat, task in order:
        entry = {"task_id": task["id"], "repeat": repeat}
        try:
            for name in sources:
                entry[name] = run_one(name, repeat, task)
        except BudgetExceeded as exc:
            return cases, str(exc)
        cases.append(entry)
    return cases, None


def evaluate(root, report, candidate, repeats=None):
    """Compare a candidate with the original on holdout tasks, and judge it when rules were registered."""
    # Imported here because selection scores its cases with this module.
    from .selection import acceptance_reports, require_frozen

    snapshot = root / "tasks.json"
    checksum = report.get("task_snapshot_sha256")
    if checksum and sha256(snapshot) != checksum:
        raise ValueError("Task snapshot changed since the experiment")
    tasks = load_json(snapshot)["holdout"]
    if not tasks:
        raise ValueError("Evaluation requires holdout tasks")
    settings = report["settings"]
    rules = settings.get("acceptance")
    if rules:
        require_frozen(root, report, candidate)
        registered = rules["holdout"]["repeats"]
        if repeats not in (None, registered):
            raise ValueError(f"The registered number of repeats is {registered}")
        repeats = registered
        if any(item["acceptance"]["status"] != UNDETERMINED for item in acceptance_reports(root)):
            raise ValueError("This candidate already has a final holdout result, which cannot be repeated")
    repeats = 1 if repeats is None else repeats
    if repeats < 1:
        raise ValueError("Evaluation repeats must be positive")
    reference_file = root / "evaluation-references.json"
    checksum = report.get("reference_snapshot_sha256")
    if checksum and sha256(reference_file) != checksum:
        raise ValueError("Private reference snapshot changed since the experiment")
    references = load_json(reference_file) if reference_file.is_file() else {}
    command = settings.get("evaluation_command")
    if not command:
        validate_references(tasks, references)
    target = candidate["target"]
    sources = {"baseline": initial_source(root, report, target), "candidate": root / candidate["source"]}
    manual = root / "manual-rule" / target if rules and "manual_rule" in rules["holdout"] else None
    if manual:
        if fingerprint(manual) != report["manual_rule_fingerprint"]:
            raise ValueError("The manual rule changed since the experiment")
        sources["manual_rule"] = manual
    changed = {name: [] if name == "baseline" else _changed_files(root, report, source, target)
               for name, source in sources.items()}
    direction = settings.get("evaluation_direction", "maximize")
    folder = root / "evaluations" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    usage = _record_holdout_use(root, report, candidate, folder.name, tasks, "acceptance" if rules else "comparison")
    limits = Limits(settings, root)
    order = [(repeat, task) for repeat in range(1, repeats + 1) for task in tasks]

    def run_one(name, repeat, task):
        return scored_case(root, report, sources[name], target, task, folder / str(repeat) / task["id"] / name,
                           references, limits, changed[name])

    cases, stop_reason = _run_cases(order, ("baseline", "candidate"), run_one)
    for entry in cases:
        before, after = (entry[name]["score"] for name in ("baseline", "candidate"))
        delta = None if before is None or after is None else after - before
        if delta is not None and direction == "minimize":
            delta = -delta
        entry["improvement"] = delta
        entry["comparison"] = "unresolved" if delta is None else (
            "improved" if delta > 0 else "regressed" if delta < 0 else "unchanged"
        )

    paired = [case["improvement"] for case in cases if case["improvement"] is not None]
    result = {
        "schema": "agent-tune.evaluation.v1", "run_id": report["run_id"],
        "candidate_id": candidate["id"], "candidate_fingerprint": fingerprint(sources["candidate"]),
        "eval_id": folder.name, "repeats": repeats, "holdout_usage": usage,
        "planned_cases": len(order), "direction": direction, "cases": cases,
        "load_coverage": _load_coverage(cases, changed["candidate"]),
        "benchmark_revision": task_digest(tasks),
        "private_reference_revision": sha256(reference_file) if reference_file.is_file() else None,
        "evaluator": {
            "command": command,
            "version": settings.get("evaluation_version") if command else "json-fields-v1",
        },
        "paired_comparisons": len(paired),
        "improvement_range": [min(paired), max(paired)] if paired else None,
        "summary": {name: _rollup([case[name] for case in cases]) for name in ("baseline", "candidate")},
        "optimization": _optimization_cost(root, report),
    }
    if rules:
        verdict = judge_holdout(rules, result, unknown_cost_calls=limits.unknown_calls)
        # The manual rule only matters, and only costs money, once everything else has passed.
        if manual and verdict["status"] == PASSED:
            manual_cases, stop_reason = _run_cases(order, ("manual_rule",), run_one)
            verdict = judge_manual_rule(
                verdict, cases, manual_cases, _load_coverage(manual_cases, changed["manual_rule"], "manual_rule"),
                unknown_cost_calls=limits.unknown_calls,
            )
            result["manual_rule_cases"] = manual_cases
        result["acceptance"] = {**verdict, "rules": rules}
    result.update(status="incomplete" if stop_reason else "complete", stop_reason=stop_reason, budget=limits.summary())
    path = folder / "report.json"
    write_json(path, result)
    return path
