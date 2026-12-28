"""Keep reviewed records of real Agent runs, from which tuning tasks can be chosen."""

import re
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from .review.artifacts import fingerprint
from .runtime.commands import load_json, write_json

SCHEMA = "agent-tune.case.v1"
SAMPLING = ("failure", "random")
OUTCOMES = ("passed", "failed", "unknown")
CAUSES = ("instructions", "tool_guidance", "model", "tool", "environment", "unknown")
TUNABLE = ("instructions", "tool_guidance")
# Without these a failure cannot be reproduced under the original conditions.
REPRODUCIBLE = ("instruction", "input", "harness", "model")
# Files are copied into the case, so later changes at the source do not alter the evidence.
FILES = ("harness", "input_files", "output_files")
OPTIONAL = ("instruction", "input", "harness", "input_files", "model", "tools", "environment",
            "run_id", "trace", "output", "output_files")
REQUIRED = ("id", "task_type", "sampling", "verdict")
TEXT = ("instruction", "model", "run_id")


def _name(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", value):
        raise ValueError(f"{field} must use letters, digits, - and _")


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be nonempty text")


def _choice(value, field, allowed):
    if value not in allowed:
        raise ValueError(f"{field} must be one of: {', '.join(allowed)}")


def _validate(draft):
    if not isinstance(draft, dict):
        raise ValueError("A case must be a JSON object")
    extra = set(draft) - {*REQUIRED, *OPTIONAL}
    if extra:
        raise ValueError(f"Unknown case fields: {', '.join(sorted(extra))}")
    missing = [field for field in REQUIRED if field not in draft]
    if missing:
        raise ValueError(f"Case fields are required: {', '.join(missing)}")
    _name(draft["id"], "id")
    _name(draft["task_type"], "task_type")
    _choice(draft["sampling"], "sampling", SAMPLING)
    for field in (*TEXT, *FILES):
        if draft.get(field) is not None:
            _text(draft[field], field)
    trace = draft.get("trace")
    if trace is not None:
        if not isinstance(trace, dict) or set(trace) != {"project_id", "trace_id", "snapshot_id"}:
            raise ValueError("trace must hold project_id, trace_id and snapshot_id")
        for field, value in trace.items():
            _text(value, f"trace.{field}")
    verdict = draft["verdict"]
    if not isinstance(verdict, dict) or set(verdict) - {"outcome", "reason", "criteria_version", "judge", "cause"}:
        raise ValueError("verdict accepts outcome, reason, criteria_version, judge and cause")
    _choice(verdict.get("outcome"), "verdict.outcome", OUTCOMES)
    for field in ("reason", "criteria_version", "judge"):
        _text(verdict.get(field), f"verdict.{field}")
    if verdict["outcome"] == "failed":
        _choice(verdict.get("cause"), "verdict.cause", CAUSES)
    elif "cause" in verdict:
        raise ValueError("verdict.cause applies to failed cases only")


def _folder(store, case_id):
    _name(case_id, "id")
    folder = Path(store) / case_id
    if not (folder / "case.json").is_file():
        raise ValueError(f"Unknown case: {case_id}")
    return folder


def add_case(store, draft_file):
    """Copy a draft and its files into the store. Missing facts are listed as unknown, never guessed."""
    draft_file = Path(draft_file).resolve(strict=True)
    draft = load_json(draft_file)
    _validate(draft)
    store = Path(store).resolve()
    store.mkdir(parents=True, exist_ok=True)
    if (store / draft["id"]).exists():
        raise ValueError(f"Case already exists: {draft['id']}")
    source = (draft.get("trace") or {}).get("project_id")
    if draft.get("run_id") is not None:
        for case in load_cases(store):
            if case["run_id"] == draft["run_id"] and (case["trace"] or {}).get("project_id") == source:
                raise ValueError(f"Run {draft['run_id']} is already recorded as case {case['id']}")
    record = {"schema": SCHEMA, **{field: draft[field] for field in REQUIRED},
              **{field: draft.get(field) for field in OPTIONAL}}
    record["unknown"] = [field for field in OPTIONAL if record[field] is None]
    record["recorded_at"] = datetime.now(UTC).isoformat()
    # A hidden staging folder keeps an interrupted copy out of the store.
    with tempfile.TemporaryDirectory(prefix=".adding-", dir=store) as temporary:
        staged = Path(temporary) / draft["id"]
        staged.mkdir()
        for field in FILES:
            if record[field] is None:
                continue
            path = draft_file.parent / Path(record[field]).expanduser()
            if store == path.resolve() or path.resolve() in store.parents:
                raise ValueError(f"{field} must not contain the case store")
            version = fingerprint(path)  # Rejects links and special files.
            target = staged / field / path.name if path.is_file() else staged / field
            target.parent.mkdir(exist_ok=True)
            shutil.copytree(path, target) if path.is_dir() else shutil.copy2(path, target)
            if fingerprint(target) != version:
                raise ValueError(f"{field} changed while it was copied")
            record[field] = {"path": target.relative_to(staged).as_posix(), "fingerprint": version}
        write_json(staged / "case.json", record)
        staged.rename(store / draft["id"])
    return store / draft["id"], record["unknown"]


def _check_files(folder, case):
    for field in FILES:
        if case[field] and fingerprint(folder / case[field]["path"]) != case[field]["fingerprint"]:
            raise ValueError(f"{field} of case {case['id']} changed after it was recorded")


def review_case(store, case_id, *, decision, reviewer, redacted=False):
    """Record a person's decision. A later change to the case makes the decision invalid."""
    folder = _folder(store, case_id)
    case = load_json(folder / "case.json")
    _choice(decision, "decision", ("confirmed", "rejected"))
    _text(reviewer, "reviewer")
    _check_files(folder, case)
    if decision == "confirmed":
        if not redacted:
            raise ValueError("Confirm only after sensitive content has been removed, then pass --redacted")
        if case["verdict"]["outcome"] == "unknown":
            raise ValueError("A case with an unknown outcome cannot be confirmed")
    path = folder / "review.json"
    write_json(path, {
        "decision": decision, "reviewer": reviewer, "redacted": redacted,
        "time": datetime.now(UTC).isoformat(), "case_sha256": fingerprint(folder / "case.json"),
    })
    return path


def _review_status(folder):
    path = folder / "review.json"
    if not path.is_file():
        return "pending"
    review = load_json(path)
    return review["decision"] if review["case_sha256"] == fingerprint(folder / "case.json") else "changed after review"


def _blockers(case):
    """List why a case cannot serve as tuning evidence."""
    verdict = case["verdict"]
    reasons = [] if case["review"] == "confirmed" else [f"review: {case['review']}"]
    if verdict["outcome"] != "failed":
        reasons.append(f"outcome: {verdict['outcome']}")
    elif verdict["cause"] not in TUNABLE:
        reasons.append(f"cause: {verdict['cause']}")
    reasons += [f"unknown: {field}" for field in REPRODUCIBLE if field in case["unknown"]]
    return reasons


def load_cases(store):
    cases = []
    for path in sorted(Path(store).glob("*/case.json")):
        case = load_json(path)
        if case.get("schema") != SCHEMA:
            raise ValueError(f"Unsupported case format: {path}")
        _check_files(path.parent, case)
        case["review"] = _review_status(path.parent)
        case["blockers"] = _blockers(case)
        cases.append(case)
    return cases


def summarize(cases):
    """Group cases by task type. Only randomly sampled cases can estimate how often the Agent fails."""
    result = {}
    for case in cases:
        row = result.setdefault(case["task_type"], {
            "cases": 0, "pending_review": 0, "tuning_evidence": [],
            "random_sample": {"confirmed": 0, "failed": 0, "not_counted": 0},
        })
        row["cases"] += 1
        row["pending_review"] += case["review"] not in ("confirmed", "rejected")
        if not case["blockers"]:
            row["tuning_evidence"].append(case["id"])
        if case["sampling"] == "random":
            confirmed = case["review"] == "confirmed"
            row["random_sample"]["confirmed"] += confirmed
            row["random_sample"]["failed"] += confirmed and case["verdict"]["outcome"] == "failed"
            row["random_sample"]["not_counted"] += not confirmed
    for row in result.values():
        sample = row["random_sample"]
        sample["failure_rate"] = sample["failed"] / sample["confirmed"] if sample["confirmed"] else None
    return result
