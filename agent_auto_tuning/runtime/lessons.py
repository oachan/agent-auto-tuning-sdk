"""Approved Lessons that a person chose for one run. Omitting the setting turns loading off."""

import hashlib
import json
from datetime import datetime, timezone

from .commands import load_json

FORMAT = "approved-lessons/0.1"
FIELDS = {"lesson_id", "revision_id", "statement", "recommendation", "applicability", "limitations",
          "evidence_task_ids", "approval"}
APPROVAL_FIELDS = {"approved_by", "approved_at", "expires_at", "binding_id"}
# The editor never sees evidence task IDs or approval data.
EDITOR_FIELDS = ("revision_id", "statement", "recommendation", "applicability", "limitations")


def _exact(value, fields, where):
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be an object")
    if value.keys() != fields:
        missing, unknown = sorted(fields - value.keys()), sorted(value.keys() - fields)
        raise ValueError(f"{where} has missing fields {missing} and unknown fields {unknown}")


def _text(value, where):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where} must be non-empty text")


def _texts(value, where):
    if not isinstance(value, list) or not value:
        raise ValueError(f"{where} must be a non-empty list")
    for item in value:
        _text(item, where)


def _time(value, where):
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        moment = None
    if moment is None or moment.tzinfo is None:
        raise ValueError(f"{where} must be an ISO 8601 time with a time zone")
    return moment


def load_approved_lessons(path, tasks):
    """Read the file once and return its bytes and Lessons, or refuse before anything runs."""
    content = path.read_bytes()
    data = json.loads(content)
    _exact(data, {"format", "purpose", "lessons"}, "approved_lessons")
    if data["format"] != FORMAT:
        raise ValueError(f"approved_lessons format must be {FORMAT}")
    if data["purpose"] != "optimizer_input":
        raise ValueError("approved_lessons purpose must be optimizer_input. Another use needs its own review")
    if not isinstance(data["lessons"], list) or not data["lessons"]:
        raise ValueError("approved_lessons has no Lessons. Remove the setting to run without them")
    held_out = {row["id"] for split in ("validation", "holdout") for row in tasks[split]}
    seen = {"lesson_id": set(), "revision_id": set()}
    for index, lesson in enumerate(data["lessons"], 1):
        where = f"approved_lessons Lesson {index}"
        _exact(lesson, FIELDS, where)
        for field in ("lesson_id", "revision_id", "statement", "recommendation", "applicability"):
            _text(lesson[field], f"{where} {field}")
        for field in ("limitations", "evidence_task_ids"):
            _texts(lesson[field], f"{where} {field}")
        for field, used in seen.items():
            if lesson[field] in used:
                raise ValueError(f"{where} repeats {field} {lesson[field]}")
            used.add(lesson[field])
        approval = lesson["approval"]
        _exact(approval, APPROVAL_FIELDS, f"{where} approval")
        _text(approval["approved_by"], f"{where} approved_by")
        if "@" in approval["approved_by"]:
            raise ValueError(f"{where} approved_by must be a role or code, not an email address")
        _time(approval["approved_at"], f"{where} approved_at")
        if approval["expires_at"] is not None:
            if _time(approval["expires_at"], f"{where} expires_at") <= datetime.now(timezone.utc):
                raise ValueError(f"{where} approval has expired and needs another review")
        if approval["binding_id"] is not None:
            _text(approval["binding_id"], f"{where} binding_id")
        leaked = sorted(held_out & set(lesson["evidence_task_ids"]))
        if leaked:
            raise ValueError(f"{where} comes from validation or holdout tasks: {', '.join(leaked)}")
    return content, data["lessons"]


def for_editor(lessons):
    return [{field: lesson[field] for field in EDITOR_FIELDS} for lesson in lessons]


def describe(content, lessons):
    if content is None:
        return {"mode": "off"}
    return {
        "mode": "loaded", "snapshot": "approved-lessons.json", "sha256": hashlib.sha256(content).hexdigest(),
        "lessons": [{"lesson_id": row["lesson_id"], "revision_id": row["revision_id"], "provided": 0, "cited": 0}
                    for row in lessons],
        "invalid_references": [],
    }


def count_usage(summary, native):
    """Count from the recorded editor calls. A citation counts only for a Lesson that call received."""
    if summary["mode"] == "off":
        return
    rows = {row["revision_id"]: row for row in summary["lessons"]}
    for row in rows.values():
        row.update(provided=0, cited=0)
    summary["invalid_references"] = []
    # Harness² keeps its calls in editors/, WikiSkill in commands/<request>/editor/.
    for file in sorted([*native.glob("editors/*/input.json"), *native.glob("commands/*/editor/input.json")]):
        provided = {lesson["revision_id"] for lesson in load_json(file).get("approved_lessons", [])}
        for revision in provided:
            rows[revision]["provided"] += 1
        try:
            if load_json(file.with_name("execution.json"))["status"] != "succeeded":
                continue
            references = load_json(file.with_name("stdout")).get("approved_lesson_refs") or []
        except (AttributeError, OSError, ValueError):
            continue
        cited = references if isinstance(references, list) else [references]
        for revision in provided:
            rows[revision]["cited"] += revision in cited
        invalid = [item for item in cited if not isinstance(item, str) or item not in provided]
        if invalid:
            summary["invalid_references"].append(
                {"call": file.parent.relative_to(native).as_posix(), "references": invalid})
