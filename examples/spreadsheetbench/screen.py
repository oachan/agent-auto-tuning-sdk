"""Measure how often the original Harness fails, before paying for a tuning round. No editor or engine runs."""

import argparse
import json
import shutil
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent_auto_tuning.cli import load_settings, load_tasks
from agent_auto_tuning.review.evaluation import scored_case
from agent_auto_tuning.runtime.commands import load_json, write_json
from agent_auto_tuning.runtime.limits import BudgetExceeded, Limits


def summarize(cases, planned, threshold):
    """Only confirmed verdicts count. The start condition stays open until every task has one."""
    wrong = [case["task_id"] for case in cases if case["success"] is False]
    judged = sum(type(case["success"]) is bool for case in cases)
    complete = judged == planned
    return {
        "planned": planned, "judged": judged, "wrong": len(wrong), "wrong_tasks": wrong,
        "failure_rate": len(wrong) / judged if judged else None, "threshold": threshold,
        "meets_start_condition": len(wrong) >= threshold * planned if complete else None,
        "without_verdict": [{"task_id": case["task_id"], "status": case["status"]}
                            for case in cases if type(case["success"]) is not bool],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--split", choices=("train", "validation"), default="validation")
    parser.add_argument("--threshold", type=float, default=0.3)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    settings = load_settings(args.config, "harness2")
    tasks = load_tasks(settings["tasks"])[args.split]
    references = load_json(settings["evaluation_references"])
    root = Path(settings["output_dir"]) / f"screen-{uuid.uuid4().hex}"
    root.mkdir(parents=True)
    shutil.copytree(settings["project"], root / "initial-project")
    limits = Limits(settings, root)
    report = {"run_id": root.name, "initial_project": "initial-project", "settings": settings, "split": args.split}
    write_json(root / "report.json", {**report, "status": "running"})

    def case(task):
        try:
            result = scored_case(root, report, root / "initial-project/harness", "harness", task,
                                 root / "cases" / task["id"], references, limits)
        except BudgetExceeded as exc:
            result = {"status": "budget_stop", "success": None, "error": str(exc)}
        print(f"{task['id']}: {result['status']}", file=sys.stderr, flush=True)
        return {"task_id": task["id"], **result}

    with ThreadPoolExecutor(args.workers) as pool:
        cases = list(pool.map(case, tasks))
    summary = summarize(cases, len(tasks), args.threshold)
    status = "complete" if summary["meets_start_condition"] is not None else "incomplete"
    write_json(root / "report.json", {**report, "status": status, "summary": summary, "cases": cases,
                                      "spending": limits.summary()})
    print(json.dumps({**summary, "spending": limits.summary(), "report": str(root / "report.json")},
                     ensure_ascii=False, indent=2))
    return int(status != "complete")


if __name__ == "__main__":
    sys.exit(main())
