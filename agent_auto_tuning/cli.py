"""CLI for running and reviewing command-based Agent tuning experiments."""

import argparse
import importlib
import json
import re
import shutil
import subprocess
import sys
import uuid
from contextlib import redirect_stdout
from pathlib import Path

from .cases import add_case, load_cases, review_case, summarize
from .engines.install import ENGINES, install_engine, verify_checkout
from .review.acceptance import validate_acceptance, validate_acceptance_tasks
from .review.adoption import apply
from .review.artifacts import assemble_candidates, candidate_diff, choose_candidate, fingerprint, native_artifacts
from .review.evaluation import evaluate, validate_references
from .review.selection import acceptance_reports, check_training, select_candidate
from .runtime.commands import load_json, sha256, write_json
from .runtime.history import draft_lessons, load_history
from .runtime.lessons import count_usage, describe, for_editor, load_approved_lessons
from .runtime.limits import BudgetExceeded, Limits, limit_warnings, validate_limits
from .runtime.scope import check_directory
from .runtime.workspace import workspace_manifest
from .setup import init_example

SPLITS = ("train", "validation", "holdout")


def load_tasks(path):
    values = load_json(path)
    if not isinstance(values, dict):
        raise ValueError("Task file must be an object of task splits")
    tasks = {}
    used = set()
    for split in SPLITS:
        rows = values.get(split, [])
        if not isinstance(rows, list):
            raise ValueError(f"{split} must contain a list")
        tasks[split] = []
        for row in rows:
            if not isinstance(row, dict) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", str(row.get("id", ""))):
                raise ValueError(f"Invalid {split} task ID")
            if not isinstance(row["id"], str) or row["id"] in used:
                raise ValueError("Task IDs must be unique strings across splits")
            if not isinstance(row.get("instruction"), str) or not row["instruction"].strip():
                raise ValueError(f"An instruction is required for {row['id']}")
            used.add(row["id"])
            tasks[split].append({
                key: row[key] for key in ("id", "instruction", "input") if key in row
            })
    if not tasks["train"]:
        raise ValueError("At least one training task is required")
    return tasks


def load_engine(engine, source):
    _, package, module_root, _ = ENGINES[engine]
    source = Path(source).resolve(strict=True)
    revision = verify_checkout(engine, source)
    module_path = source / module_root
    sys.path.insert(0, str(module_path))
    native = importlib.import_module(package)
    if module_path not in Path(native.__file__).resolve().parents:
        raise ValueError(f"{engine} imported from a different location")
    return importlib.import_module(f".engines.{engine}_adapter", __package__), revision


def load_settings(config, engine):
    config = Path(config).resolve(strict=True)
    settings = load_json(config)
    if not isinstance(settings, dict):
        raise ValueError("Configuration must be a JSON object")
    for field in ("project", "tasks", "output_dir"):
        settings[field] = str((config.parent / settings[field]).resolve())
    if not settings.get("history_only"):
        settings["engine_source"] = str((config.parent / settings["engine_source"]).resolve())
    for field in ("trace_jsonl", "evaluation_references", "approved_lessons"):
        if field in settings:
            settings[field] = str((config.parent / settings[field]).resolve())
    if settings.get("evaluation_direction", "maximize") not in ("maximize", "minimize"):
        raise ValueError("evaluation_direction must be maximize or minimize")
    if type(settings.get("history_only", False)) is not bool:
        raise ValueError("history_only must be a boolean")
    if settings.get("history_only") and not settings.get("trace_jsonl"):
        raise ValueError("history_only requires trace_jsonl")
    if settings.get("history_only") and "approved_lessons" in settings:
        raise ValueError("history_only drafts Lessons from traces and cannot load approved_lessons")
    for name in ("agent_command", "editor_command", "selection_command", "evaluation_command"):
        if settings.get("history_only") and name != "editor_command":
            continue
        if name not in settings and (name == "evaluation_command" or (name == "selection_command" and engine == "harness2")):
            continue
        command = settings.get(name)
        if not isinstance(command, list) or not command or not all(isinstance(arg, str) for arg in command):
            raise ValueError(f"{name} must be a nonempty argument array")
    settings.setdefault("timeout", 120)
    if type(settings["timeout"]) is not int or settings["timeout"] < 1:
        raise ValueError("timeout must be a positive integer")
    if not isinstance(settings.get("engine_options", {}), dict):
        raise ValueError("engine_options must be an object")
    validate_limits(settings, config.parent)
    validate_acceptance(settings, config.parent)
    return settings


def prepare_experiment(config, engine):
    settings = load_settings(config, engine)
    project = Path(settings["project"])
    output = Path(settings["output_dir"])
    if output == project or project in output.parents:
        raise ValueError("Run output must be outside the source project")
    if not project.is_dir():
        raise ValueError("Project directory does not exist")
    tasks = load_tasks(settings["tasks"])
    approved = (None, [])
    if "approved_lessons" in settings:
        source = Path(settings["approved_lessons"])
        if project in source.parents:
            raise ValueError("approved_lessons must be outside the project, or the Agent could read it")
        approved = load_approved_lessons(source, tasks)
    history_only = settings.get("history_only", False)
    if engine == "wikiskill" and not tasks["validation"] and not history_only:
        raise ValueError("WikiSkill requires validation tasks")
    if engine == "harness2" and settings.get("trace_jsonl") and not history_only:
        raise ValueError("Pinned Harness² runs fresh probes and has no historical trace ingest")
    history = load_history(settings["trace_jsonl"], tasks["train"]) if settings.get("trace_jsonl") else {}
    adapter, revision = (None, None) if history_only else load_engine(engine, settings["engine_source"])
    references = None
    if settings.get("evaluation_references"):
        references = load_json(settings["evaluation_references"])
        if not isinstance(references, dict):
            raise ValueError("evaluation_references must map task IDs to private values")
        if not settings.get("evaluation_command"):
            validate_references(tasks["holdout"], references)
    if adapter:
        validate_acceptance_tasks(settings, tasks)
        if settings.get("acceptance") and not settings.get("evaluation_command"):
            validate_references(tasks["train"], references or {}, "training")
            validate_references(tasks["validation"], references or {}, "validation")
            validate_references(tasks["holdout"], references or {})
        entry = project / ("harness/systemprompt.md" if engine == "harness2" else "SKILL.md")
        if not entry.is_file():
            raise ValueError(f"Missing initial Harness or Skill: {entry}")
    return settings, tasks, history, adapter, revision, references, approved


def _warnings(settings):
    warnings = limit_warnings(settings)
    if "acceptance" not in settings and not settings.get("history_only"):
        warnings.append("no acceptance rules are registered, so no candidate from this run can be applied "
                        "and tuning starts even if the original already passes")
    return warnings


def _start_message(check):
    if check["status"] == "all_passed":
        return "Start check: the original passed every training task, so tuning did not start"
    reasons = ", ".join(f"{row['task_id']} ({row['reason']})" for row in check["unresolved"])
    return f"Start check: no confirmed wrong answer, and these training tasks have no verdict: {reasons}"


def _snapshot_manual_rule(root, report, initial, target):
    """Keep the hand-written rule with the run. It may change only what a candidate may change."""
    source = Path(report["settings"]["acceptance"]["holdout"]["manual_rule"])
    copy = root / "manual-rule" / target
    copy.parent.mkdir()
    if target == "harness":
        if not source.is_dir():
            raise ValueError("manual_rule must be a complete Harness directory")
        shutil.copytree(source, copy)
        check_directory(initial / target, copy)
    else:
        if not source.is_file():
            raise ValueError("manual_rule must be a Skill file")
        shutil.copy2(source, copy)
    report["manual_rule_fingerprint"] = fingerprint(copy)


def run_experiment(config, engine):
    settings, tasks, history, adapter, revision, references, (lesson_file, lessons) = prepare_experiment(config, engine)
    project = Path(settings["project"])
    output = Path(settings["output_dir"])
    for warning in _warnings(settings):
        print(f"Warning: {warning}", file=sys.stderr)
    before = workspace_manifest(project)
    root = output / uuid.uuid4().hex
    root.mkdir(parents=True)
    initial = root / "initial-project"
    shutil.copytree(project, initial)
    if workspace_manifest(initial) != before:
        raise ValueError("Project changed during snapshot")
    native = root / "native"
    native.mkdir()
    limits = Limits(settings, root)
    report = {
        "run_id": root.name, "engine": engine, "engine_revision": revision,
        "settings": settings, "task_order": {split: [row["id"] for row in tasks[split]] for split in SPLITS},
        "initial_project": "initial-project", "initial_manifest": before,
        "native": "native", "status": "running", "adoption_records": "adoptions",
        "budget": {"command_timeout_seconds": settings["timeout"], "engine_options": settings.get("engine_options", {})},
        "approved_lessons": describe(lesson_file, lessons),
    }
    if lesson_file is not None:
        (root / report["approved_lessons"]["snapshot"]).write_bytes(lesson_file)
    write_json(root / "report.json", report)
    # Held-out task bodies and reference values stay outside both native workflows.
    write_json(root / "tasks.json", tasks)
    report["task_snapshot_sha256"] = sha256(root / "tasks.json")
    if history:
        write_json(root / "history.json", history)
    if references is not None:
        write_json(root / "evaluation-references.json", references)
        report["reference_snapshot_sha256"] = sha256(root / "evaluation-references.json")

    rules = settings.get("acceptance") if adapter else None
    target = "harness" if engine == "harness2" else "SKILL.md"
    try:
        if rules and "manual_rule" in rules["holdout"]:
            _snapshot_manual_rule(root, report, initial, target)
        if rules:
            report["start_check"] = check_training(root, report, target, limits)
        if rules and report["start_check"]["status"] != "failures_found":
            passed = report["start_check"]["status"] == "all_passed"
            report["status"] = "stopped" if passed else "incomplete"
            if not passed:
                report["error"] = _start_message(report["start_check"])
        elif adapter is None:
            report["status"] = draft_lessons(native, settings, history, initial, limits)
            report["effectiveness"] = "unverified"
        else:
            with (native / "controller.log").open("w", encoding="utf-8") as log, redirect_stdout(log):
                report["status"] = adapter.run(
                    native, settings, {split: tasks[split] for split in ("train", "validation")}, initial, limits,
                    for_editor(lessons),
                )
            if report["status"] == "complete":
                report["candidate_fingerprints"], report["rejected_candidates"] = assemble_candidates(root, report)
                if rules and not limits.stopped:
                    report["selection"] = select_candidate(root, report, limits)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        report["status"] = "failed"
        report["error"] = str(exc)
    except BudgetExceeded:
        pass
    if limits.stopped:
        # Native engines may absorb the stop as failed trials, so the budget decides the status.
        report["status"] = "incomplete"
        report["error"] = limits.stopped
    count_usage(report["approved_lessons"], native)
    report["spending"] = limits.summary()
    report["source_preserved"] = workspace_manifest(project) == before
    write_json(root / "report.json", report)
    return root, report


def _review(args):
    root = args.run.resolve(strict=True)
    report = load_json(root / "report.json")
    if args.action == "status":
        candidates, lessons = native_artifacts(root, report)
        print(json.dumps({
            "run_id": report["run_id"], "engine": report["engine"],
            "status": report["status"], "error": report.get("error"),
            "spending": report.get("spending"), "rejected_candidates": report.get("rejected_candidates", {}),
            "candidates": [item["id"] for item in candidates], "lesson_count": len(lessons),
            "start_check": report.get("start_check"), "selection": report.get("selection"),
            "approved_lessons": report.get("approved_lessons"),
            "acceptance": [
                {"evaluation_id": item["eval_id"], "status": item["acceptance"]["status"]}
                for item in acceptance_reports(root)
            ],
            "evaluations": sorted(str(path) for path in (root / "evaluations").glob("*/report.json")),
        }, ensure_ascii=False, indent=2))
        return 0
    if args.action == "lesson":
        _, lessons = native_artifacts(root, report)
        if args.lesson_action == "inspect":
            lesson = next((item for item in lessons if item["id"] == args.lesson_id), None)
            if lesson is None:
                raise ValueError(f"Unknown Lesson: {args.lesson_id}")
            print(json.dumps(lesson, ensure_ascii=False, indent=2))
        elif args.lesson_action == "export":
            print(json.dumps(lessons, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(
                [{"id": item["id"], "native_ref": item["native_ref"], "usage": item["usage"]["status"]}
                 for item in lessons], ensure_ascii=False, indent=2,
            ))
        return 0

    initial = root / report["initial_project"]
    if workspace_manifest(initial) != report["initial_manifest"]:
        raise ValueError("Initial project snapshot changed since the experiment")
    check = report.get("start_check")
    if check and check["status"] != "failures_found":
        raise ValueError(_start_message(check))
    # Validation already chose one, so it is the default for every review command.
    selected = args.candidate or (report.get("selection") or {}).get("candidate_id")
    candidate = choose_candidate(root, report, selected, viewing=args.action == "diff")
    if args.action == "diff":
        print(candidate_diff(root, report, candidate), end="")
    elif args.action == "evaluate":
        path = evaluate(root, report, candidate, args.repeats)
        result = load_json(path)
        if result["stop_reason"]:
            print(result["stop_reason"], file=sys.stderr)
        if result["holdout_usage"]["earlier_uses"]:
            print(f"Warning: these holdout tasks were already used {result['holdout_usage']['earlier_uses']} times. "
                  "Replace them if an earlier result shaped the design or the candidate", file=sys.stderr)
        if "acceptance" in result:
            print(f"Acceptance: {result['acceptance']['status']}", file=sys.stderr)
            for check in result["acceptance"]["checks"]:
                details = {key: value for key, value in check.items() if key not in ("name", "status")}
                print(f"  {check['name']}: {check['status']} {json.dumps(details, ensure_ascii=False)}",
                      file=sys.stderr)
        if args.summary:
            print(f"Candidate {candidate['id']} | evaluation {result['eval_id']}", file=sys.stderr)
            for case in result["cases"]:
                print(
                    f"{case['task_id']} #{case['repeat']}: {case['comparison']} "
                    f"({case['baseline']['status']} -> {case['candidate']['status']})",
                    file=sys.stderr,
                )
            print(f"Paired: {result['paired_comparisons']}/{result['planned_cases']}", file=sys.stderr)
            for name in result["load_coverage"]["unconfirmed"]:
                print(f"No load evidence for changed file: {name}", file=sys.stderr)
        print(path)
        return int(result["status"] != "complete")
    else:
        print(apply(root, report, candidate, args.target))
    return 0


def _case(args):
    if args.case_action == "add":
        folder, unknown = add_case(args.store, args.draft)
        if unknown:
            print(f"Recorded as unknown: {', '.join(unknown)}", file=sys.stderr)
        print(folder)
    elif args.case_action == "review":
        print(review_case(args.store, args.case_id, decision=args.decision, reviewer=args.reviewer,
                          redacted=args.redacted))
    else:
        cases = load_cases(args.store.resolve(strict=True))
        fields = ("id", "task_type", "sampling", "verdict", "review", "unknown", "blockers")
        print(json.dumps({"task_types": summarize(cases),
                          "cases": [{field: item[field] for field in fields} for item in cases]},
                         ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="agent-tune", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    install = sub.add_parser("install-engine", help="Download a pinned native engine")
    install.add_argument("engine", choices=ENGINES)
    install.add_argument("--directory", type=Path, required=True)
    init = sub.add_parser("init", help="Copy a runnable example and ledger/GUIDE.md for custom Agents")
    init.add_argument("--directory", type=Path, required=True)
    init.add_argument("--engine-source", type=Path, required=True)
    init.add_argument("--editor-variant", choices=("candidate", "tie"), default="candidate")
    for action in ("run", "check"):
        command = sub.add_parser(action)
        command.add_argument("--engine", choices=ENGINES, required=True)
        command.add_argument("--config", type=Path, required=True)
    status = sub.add_parser("status", help="List run outputs and candidate IDs")
    status.add_argument("--run", type=Path, required=True)
    lesson = sub.add_parser("lesson").add_subparsers(dest="lesson_action", required=True)
    for action in ("list", "inspect", "export"):
        command = lesson.add_parser(action)
        command.add_argument("--run", type=Path, required=True)
        if action == "inspect":
            command.add_argument("lesson_id")
    for action in ("diff", "evaluate", "apply"):
        command = sub.add_parser(action)
        command.add_argument("--run", type=Path, required=True)
        command.add_argument("--candidate")
        if action == "evaluate":
            command.add_argument("--repeats", type=int, help="Defaults to the registered number, or 1")
            command.add_argument("--summary", action="store_true",
                                 help="Print per-task comparisons to stderr, keeping the report path on stdout")
        elif action == "apply":
            command.add_argument("--target", type=Path, required=True)
    case = sub.add_parser("case", help="Record and review real Agent runs").add_subparsers(
        dest="case_action", required=True)
    for action in ("add", "list", "review"):
        command = case.add_parser(action)
        command.add_argument("--store", type=Path, required=True)
        if action == "add":
            command.add_argument("draft", type=Path)
        elif action == "review":
            command.add_argument("case_id")
            command.add_argument("--decision", choices=("confirmed", "rejected"), required=True)
            command.add_argument("--reviewer", required=True)
            command.add_argument("--redacted", action="store_true", help="Sensitive content has been removed")
    args = parser.parse_args(argv)
    try:
        if args.action == "case":
            return _case(args)
        if args.action == "install-engine":
            print(install_engine(args.engine, args.directory))
            return 0
        if args.action == "init":
            print(init_example(args.directory, args.engine_source, args.editor_variant))
            return 0
        if args.action == "check":
            settings, tasks, _, _, revision, _, _ = prepare_experiment(args.config, args.engine)
            for warning in _warnings(settings):
                print(f"Warning: {warning}", file=sys.stderr)
            print(json.dumps({"engine": args.engine, "revision": revision,
                              "task_counts": {split: len(rows) for split, rows in tasks.items()}}))
            return 0
        if args.action != "run":
            return _review(args)
        root, report = run_experiment(args.config, args.engine)
    except (OSError, ValueError, TypeError, KeyError, ImportError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"agent-tune: {exc}\n")
    print(root)
    if report.get("error"):
        print(report["error"], file=sys.stderr)
    if report["status"] == "stopped":
        print(_start_message(report["start_check"]), file=sys.stderr)
    approved = report["approved_lessons"]
    if any(row["provided"] for row in approved.get("lessons", [])) and not any(
            row["cited"] for row in approved["lessons"]):
        print("Warning: the editor received the approved Lessons but cited none of them", file=sys.stderr)
    selection = report.get("selection")
    if selection:
        print(f"Validation: {selection['candidate_id']} is frozen for acceptance" if selection["candidate_id"] else
              f"Validation: {selection['status']}, no candidate beat the original. The original stays",
              file=sys.stderr)
    return int(report["status"] not in ("complete", "draft", "stopped") or not report["source_preserved"])


if __name__ == "__main__":
    sys.exit(main())
