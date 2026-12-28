"""Decide whether tuning starts, then freeze at most one candidate. Scores never reach the engine or editor."""

import json
from datetime import UTC, datetime

from ..runtime.commands import load_json, write_json
from ..runtime.scope import check_directory
from .acceptance import FAILED, PASSED, UNDETERMINED, compare
from .artifacts import choose_candidate, fingerprint, native_artifacts
from .evaluation import initial_source, scored_case


def check_training(root, report, target, limits):
    """Run the original on every training task. Tuning needs at least one confirmed wrong answer."""
    repeats = report["settings"]["acceptance"]["training"]["repeats"]
    tasks = load_json(root / "tasks.json")["train"]
    reference_file = root / "evaluation-references.json"
    references = load_json(reference_file) if reference_file.is_file() else {}
    folder = root / "start-check"
    folder.mkdir()
    cases = []
    for repeat, task in ((repeat, task) for repeat in range(1, repeats + 1) for task in tasks):
        result = scored_case(
            root, report, initial_source(root, report, target), target, task,
            folder / str(repeat) / task["id"], references, limits,
        )
        cases.append({"task_id": task["id"], "repeat": repeat, "original": result})
    # Agent and scorer errors are not wrong answers, so they are reported on their own.
    failed = sorted({case["task_id"] for case in cases if case["original"]["success"] is False})
    unresolved = [
        {"task_id": case["task_id"], "repeat": case["repeat"],
         "reason": "no success verdict" if case["original"]["status"] == "scored" else case["original"]["status"]}
        for case in cases if type(case["original"]["success"]) is not bool
    ]
    status = "failures_found" if failed else UNDETERMINED if unresolved else "all_passed"
    write_json(folder / "report.json", {"status": status, "cases": cases})
    return {"status": status, "tasks": len(tasks), "repeats": repeats, "runs": len(cases),
            "runs_with_cost": sum(case["original"]["agent_cost_usd"] is not None for case in cases),
            "failed_tasks": failed,
            "unresolved": unresolved, "report": "start-check/report.json"}


def select_candidate(root, report, limits):
    """Compare each distinct candidate with the original. Nothing is frozen unless one is better."""
    settings = report["settings"]
    rules = settings["acceptance"]
    tasks = load_json(root / "tasks.json")["validation"]
    reference_file = root / "evaluation-references.json"
    references = load_json(reference_file) if reference_file.is_file() else {}
    folder = root / "selection"
    folder.mkdir()
    rows, tested = [], []
    for listed in native_artifacts(root, report)[0]:
        row = {"candidate_id": listed["id"], "status": None}
        rows.append(row)
        if listed["id"] in report.get("rejected_candidates", {}):
            row.update(status=FAILED, reason="outside the editable scope")
            continue
        candidate = choose_candidate(root, report, listed["id"])
        row["fingerprint"] = fingerprint(root / candidate["source"])
        original = initial_source(root, report, candidate["target"])
        if _unchanged(original, root / candidate["source"]):
            row.update(status=FAILED, reason="same as the original")
            continue
        twin = next((item for item, _ in tested if item["fingerprint"] == row["fingerprint"]), None)
        if twin:
            row.update(status="duplicate", reason=f"same content as {twin['candidate_id']}")
            continue
        tested.append((row, candidate))

    repeats = rules["validation"]["repeats"]
    cases = []
    if tested:
        target = tested[0][1]["target"]
        sources = {"baseline": initial_source(root, report, target)}
        sources.update({f"candidate-{index}": root / candidate["source"]
                        for index, (_, candidate) in enumerate(tested, 1)})
        for repeat, task in ((repeat, task) for repeat in range(1, repeats + 1) for task in tasks):
            entry = {"task_id": task["id"], "repeat": repeat}
            for name, source in sources.items():
                entry[name] = scored_case(
                    root, report, source, target, task, folder / str(repeat) / task["id"] / name,
                    references, limits,
                )
            cases.append(entry)
    for index, (row, _) in enumerate(tested, 1):
        row.update(compare(cases, repeats * len(tasks), rules["validation"], rules["must_not_worsen"],
                           after=f"candidate-{index}"))
    eligible = [row for row, _ in tested if row["status"] == PASSED]
    # max keeps the first of equal candidates, so ties follow the order shown by `status`.
    chosen = max(eligible, key=lambda row: row["counts"]["candidate_correct"], default=None)
    status = "selected" if chosen else UNDETERMINED if any(row["status"] == UNDETERMINED for row in rows) else "none"
    write_json(folder / "report.json", {"candidates": rows, "cases": cases, "status": status})
    return {
        "status": status, "candidate_id": chosen and chosen["candidate_id"],
        "fingerprint": chosen and chosen["fingerprint"], "frozen_at": datetime.now(UTC).isoformat(),
        "candidates": [{key: row[key] for key in ("candidate_id", "status", "reason", "counts") if key in row}
                       for row in rows],
        "report": "selection/report.json",
    }


def _unchanged(original, source):
    return not check_directory(original, source) if original.is_dir() else fingerprint(original) == fingerprint(source)


def require_frozen(root, report, candidate):
    """Allow only the candidate that validation froze, with its content unchanged."""
    if not report["settings"].get("acceptance"):
        raise ValueError("No acceptance rules were registered before this run, so nothing can be adopted from it")
    selection = report.get("selection") or {}
    if selection.get("status") != "selected":
        raise ValueError("Validation did not freeze a candidate that beats the original. The original stays")
    if candidate["id"] != selection["candidate_id"]:
        raise ValueError(f"Validation froze {selection['candidate_id']}. Other candidates cannot be accepted")
    if fingerprint(root / candidate["source"]) != selection["fingerprint"]:
        raise ValueError("The frozen candidate changed after validation")


def acceptance_reports(root):
    reports = [load_json(path) for path in sorted((root / "evaluations").glob("*/report.json"))]
    return [item for item in reports if item.get("acceptance")]


def require_passed(root, report, candidate):
    """Return the evaluation that lets this candidate be adopted. There is no override."""
    require_frozen(root, report, candidate)
    results = acceptance_reports(root)
    if not results:
        raise ValueError("The frozen candidate has no holdout result yet. Run evaluate first")
    states = [item["acceptance"]["status"] for item in results]
    if FAILED in states:
        raise ValueError("The candidate failed acceptance and cannot be adopted")
    if PASSED not in states:
        raise ValueError("Acceptance is undetermined, so the candidate cannot be adopted")
    result = results[states.index(PASSED)]
    same = (
        result["run_id"] == report["run_id"] and result["candidate_id"] == candidate["id"]
        and result["candidate_fingerprint"] == json.loads(json.dumps(fingerprint(root / candidate["source"])))
        and result["acceptance"]["rules"] == report["settings"]["acceptance"]
    )
    if not same:
        raise ValueError("The passing evaluation does not match this run, candidate or registered rules")
    return result
