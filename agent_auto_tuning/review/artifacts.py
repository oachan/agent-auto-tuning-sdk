"""Read reviewable Lesson and candidate records from native experiment outputs."""

import difflib
import hashlib
import json
from pathlib import Path

from ..runtime.commands import load_json, read_text, sha256
from ..runtime.scope import ScopeViolation, assemble, check_directory, record_rejection
from ..runtime.workspace import workspace_manifest


def _ref(root, path):
    return Path(path).resolve().relative_to(root.resolve()).as_posix()


def _loaded_run(root, execution):
    trace = execution.get("trace")
    steps = []
    if trace:
        try:
            for line in read_text(trace).splitlines():
                event = json.loads(line)
                if isinstance(event, dict) and event.get("run_id") == execution["run_id"] and event.get("step_id"):
                    steps.append(event["step_id"])
        except (OSError, ValueError):
            pass
    return {
        "run_id": execution["run_id"],
        "steps": steps,
        "execution_status": execution["status"],
        "trace": _ref(root, trace) if trace else None,
        "source": execution.get("source"),
        "step_id": (execution.get("load", {}).get("event") or {}).get("step_id"),
    }


def harness2_artifacts(root, native):
    outputs = []
    lessons = []
    editors = {}
    for file in sorted((native / "editors").glob("*/execution.json")):
        execution = load_json(file)
        if execution["status"] == "succeeded":
            try:
                reply = load_json(execution["stdout"])
            except ValueError:
                continue
            editors.setdefault(Path(execution["workspace"]), []).append((file, reply))
    summaries = [load_json(path) for path in sorted((native / "runs").glob("*/*/summary.json"))]
    for summary in summaries:
        task_id = summary["task_id"]
        for mode, selection in summary["selections"].items():
            if not selection["ok"] or not selection["chosen_run_dir"]:
                continue
            chosen = Path(selection["chosen_run_dir"])
            _ref(native, chosen)
            run_id = Path(selection["chosen_run_id"])
            native_task = native / "runs" / run_id.parent
            selected = native / "initial-harness" if selection["chosen_is_base"] else (
                native_task / "harnesses" / selection["chosen_label"]
            )
            candidate_id = f"{task_id}:{mode}"
            evidence = []
            base_runs = [Path(base["run_dir"]) for base in summary["base"]]
            trial_runs = sorted(chosen.parent.glob("*/command/execution.json"))
            for path in dict.fromkeys([base / "command/execution.json" for base in base_runs] + trial_runs):
                if path.is_file():
                    evidence.append(_loaded_run(root, load_json(path)))
            outputs.append({
                "id": candidate_id, "target": "harness", "source": _ref(root, selected),
                "native_verdict": "baseline" if selection["chosen_is_base"] else "selected",
                "native_evidence": _ref(root, native_task),
                "native_reason": selection["why"],
            })
            experience = selection.get("experience")
            if not isinstance(experience, dict) or not experience.get("lesson"):
                continue
            lesson_id = f"harness2:{candidate_id}"
            later_contexts = sorted((native / "runs").glob(
                f"*/*/context/*/library/harnesses/{task_id}/EXPERIENCE.md"
            ))
            citations = []
            for context in later_contexts:
                context_root = context.parents[3]
                relative = context.relative_to(context_root).as_posix()
                for file, reply in editors.get(context_root, []):
                    if relative in (reply.get("lesson_refs") or []):
                        citations.append(_ref(root, file))
            lessons.append({
                "id": lesson_id,
                "native_ref": _ref(root, native_task / "selection" / f"{mode}{summary['k']}" / "selection.json"),
                "content": experience,
                "evidence": evidence,
                "candidates": [candidate_id],
                "usage": {
                    "status": "cited" if citations else "provided_in_context" if later_contexts else "untraceable",
                    "refs": [_ref(root, path) for path in later_contexts],
                    "citations": citations,
                },
            })
    return outputs, lessons


def wikiskill_artifacts(root, native):
    if not (native / "native-report.json").is_file():
        return [], []
    report = load_json(native / "native-report.json")
    workspace = native / "workspace"
    outputs = [
        {"id": f"round:{round_['round']}", "target": "SKILL.md",
         "source": _ref(root, workspace / round_["candidate_skill"]["file"]),
         "native_verdict": round_["verdict"], "native_reason": round_["note"],
         "native_evidence": _ref(root, native / "native-report.json")}
        for round_ in report["rounds"] if round_["candidate_skill"]
    ]
    lessons = []
    snapshots = {}
    for journal in sorted((workspace / "events").glob("*.json")):
        event = load_json(journal)
        if event["type"] == "wiki":
            for name, pattern in event["value"]["patterns"].items():
                version = hashlib.sha256(json.dumps([name, pattern], sort_keys=True).encode()).hexdigest()[:16]
                snapshots[(name, version)] = (pattern, journal)
    contexts = sorted((workspace / "requests").glob("*/context.json"))
    for (name, version), (pattern, journal) in snapshots.items():
        refs = []
        for request in pattern["sources"]:
            record = native / "commands" / request / "agent/execution.json"
            item = _loaded_run(root, load_json(record)) if record.is_file() else {}
            refs.append({**item, "native_request": request})
        later_contexts = []
        related_candidates = []
        citations = []
        for path in contexts:
            context = load_json(path)
            exposed = context.get("wiki", {}).get(name, {})
            if any(exposed.get(field) != pattern[field] for field in ("content", "sources")):
                continue
            request = load_json(path.with_name("request.json"))
            related = f"round:{request['round']}"
            if request["kind"] == "proposer" and any(row["id"] == related for row in outputs):
                related_candidates.append(related)
                editor_output = native / "commands" / request["id"] / "editor/stdout"
                if editor_output.is_file():
                    reply = load_json(editor_output)
                    if context["wiki"][name]["source_id"] in (reply.get("pattern_refs") or []):
                        citations.append(_ref(root, editor_output))
            later_contexts.append(_ref(root, path))
        lessons.append({
            "id": f"wikiskill:{version}",
            "native_ref": _ref(root, journal),
            "content": {"name": name, **pattern},
            "evidence": refs,
            "candidates": sorted(set(related_candidates)),
            "usage": {
                "status": "cited" if citations else "provided_in_context" if later_contexts else "untraceable",
                "refs": sorted(later_contexts),
                "citations": sorted(citations),
            },
        })
    return outputs, lessons


def native_artifacts(root, report):
    draft = root / report["native"] / "historical-draft.json"
    if draft.is_file():
        data = load_json(draft)
        return [], [
            {"id": f"draft:{index}", "native_ref": None, "draft_ref": _ref(root, draft),
             "engine": None, "experiment_id": report["run_id"], "content": pattern,
             "effectiveness": "unverified", "candidates": [],
             "usage": {"status": "untraceable", "refs": []},
             "evidence": [
                 {**row, "trace": _ref(root, row["trace"])} for row in data["evidence"]
                 if row["run_id"] in pattern["sources"]
             ]}
            for index, pattern in enumerate(data["drafts"], 1)
        ]
    reader = harness2_artifacts if report["engine"] == "harness2" else wikiskill_artifacts
    candidates, lessons = reader(root, root / report["native"])
    for item in lessons:
        item.update({"engine": report["engine"], "engine_revision": report["engine_revision"],
                     "experiment_id": report["run_id"]})
    return candidates, lessons


def fingerprint(path):
    if path.is_symlink():
        raise ValueError("Harness path cannot be a symbolic link")
    return workspace_manifest(path) if path.is_dir() else sha256(path)


def assemble_candidates(root, report):
    """Rebuild each Harness² candidate from the original Harness and record scope violations."""
    fingerprints, rejected = {}, {}
    for candidate in native_artifacts(root, report)[0]:
        source = root / candidate["source"]
        if candidate["target"] == "harness":
            destination = _assembled(root, candidate)
            try:
                assemble(root / report["initial_project"] / "harness",
                         root / report["native"] / "initial-harness", source, destination)
            except ScopeViolation as exc:
                rejected[candidate["id"]] = exc.violations
                record_rejection(root / "scope-rejections.jsonl", "before-evaluation", candidate["id"], exc.violations)
                continue
            source = destination
        fingerprints[candidate["id"]] = fingerprint(source)
    return fingerprints, rejected


def _assembled(root, candidate):
    return root / "candidates" / candidate["id"].replace(":", "__") / "harness"


def choose_candidate(root, report, candidate_id, *, viewing=False):
    """Select a candidate. Only `viewing` may return one that broke the editable scope."""
    candidates, _ = native_artifacts(root, report)
    if candidate_id is None and len(candidates) == 1:
        candidate_id = candidates[0]["id"]
    for candidate in candidates:
        if candidate["id"] == candidate_id:
            blocked = report.get("rejected_candidates", {}).get(candidate_id)
            if blocked:
                if viewing:
                    return candidate
                raise ScopeViolation(blocked)
            if candidate["target"] == "harness":
                path = _assembled(root, candidate)
                if not path.is_dir():
                    raise ValueError("This run predates the editable-scope check. Run the experiment again")
                candidate = {**candidate, "source": _ref(root, path)}
            expected = report.get("candidate_fingerprints", {}).get(candidate_id)
            if expected is not None and fingerprint(root / candidate["source"]) != expected:
                raise ValueError("Native candidate changed since the experiment")
            if candidate["target"] == "harness" and not viewing:
                check_directory(root / report["initial_project"] / "harness", root / candidate["source"])
            return candidate
    available = ", ".join(candidate["id"] for candidate in candidates) or "(none)"
    raise ValueError(f"Specify --candidate with one of: {available}")


def _text_files(path):
    if path.is_file():
        return {".": path}
    return {file.relative_to(path).as_posix(): file for file in path.rglob("*") if file.is_file()}


def candidate_diff(root, report, candidate):
    target = candidate["target"]
    before = _text_files(root / report["initial_project"] / target)
    after = _text_files(root / candidate["source"])
    chunks = []
    for rel in sorted(before.keys() | after.keys()):
        name = target if rel == "." else f"{target}/{rel}"
        left, right = before.get(rel), after.get(rel)
        labels = (f"a/{name}" if left else "/dev/null", f"b/{name}" if right else "/dev/null")
        try:
            a = read_text(left).splitlines(keepends=True) if left else []
            b = read_text(right).splitlines(keepends=True) if right else []
        except UnicodeError:
            if not left or not right or left.read_bytes() != right.read_bytes():
                chunks.append(f"Binary files {labels[0]} and {labels[1]} differ\n")
            continue
        if a == b and (left is None or right is None):
            chunks.append(f"Empty file {'added' if right else 'removed'}: {name}\n")
        for line in difflib.unified_diff(a, b, *labels):
            chunks.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(chunks)
