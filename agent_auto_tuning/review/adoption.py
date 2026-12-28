"""Explicitly apply a reviewed candidate while preserving a restorable baseline."""

import os
import shutil
import tempfile
import uuid
from pathlib import Path

from .artifacts import fingerprint
from .selection import require_passed
from ..runtime.commands import write_json
from ..runtime.scope import ScopeViolation, check_directory, record_rejection


def apply(root, report, candidate, target):
    if report["status"] != "complete" or not report["source_preserved"]:
        raise ValueError("Adoption requires a completed experiment with an intact original workspace")
    accepted = require_passed(root, report, candidate)
    target = Path(target).resolve(strict=True)
    if not target.is_dir() or target == root or root in target.parents or target in root.parents:
        raise ValueError("Use a target project directory outside the experiment")
    component = target / candidate["target"]
    baseline = root / report["initial_project"] / candidate["target"]
    source = root / candidate["source"]
    adoption_id = uuid.uuid4().hex
    record = root / "adoptions" / adoption_id
    record.mkdir(parents=True)
    expected = fingerprint(baseline)
    replacement = fingerprint(source)
    data = {
        "id": adoption_id, "run_id": report["run_id"], "candidate_id": candidate["id"],
        "evaluation_id": accepted["eval_id"],
        "target": str(component), "baseline": expected, "candidate": replacement,
        "status": "pending",
    }
    receipt = record / "receipt.json"
    write_json(receipt, data)
    lock = target / ".agent-tune-apply.lock"
    locked = False
    try:
        lock.mkdir()
        locked = True
        if fingerprint(component) != expected:
            raise ValueError("Target Harness changed since the experiment baseline")
        with tempfile.TemporaryDirectory(prefix=".agent-tune-stage-", dir=target) as staging:
            staged = Path(staging) / component.name
            backup = target / f".agent-tune-backup-{adoption_id}"
            if source.is_dir():
                shutil.copytree(source, staged)
            else:
                shutil.copy2(source, staged)
            if fingerprint(staged) != replacement:
                raise ValueError("Candidate changed during staging")
            if fingerprint(component) != expected:
                raise ValueError("Target Harness changed while staging the candidate")
            if component.is_dir():
                try:
                    check_directory(component, staged)
                except ScopeViolation as exc:
                    data["violations"] = exc.violations
                    record_rejection(root / "scope-rejections.jsonl", "before-apply", candidate["id"], exc.violations)
                    raise
            data["backup"] = str(backup)
            write_json(receipt, data)
            os.rename(component, backup)
            try:
                os.rename(staged, component)
            except OSError:
                os.rename(backup, component)
                raise
        data["status"] = "applied"
    except (OSError, ValueError) as exc:
        data["status"] = "failed"
        data["error"] = str(exc)
        raise
    finally:
        try:
            write_json(receipt, data)
        finally:
            if locked:
                lock.rmdir()
    return receipt
