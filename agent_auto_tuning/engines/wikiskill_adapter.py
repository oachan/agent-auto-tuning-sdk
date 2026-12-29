"""Drive the pinned WikiSkill product loop using its own scoring and gate."""

import shutil

from wikiskill import product, product_views

from ..runtime.commands import harness_evidence, invoke, load_json, read_text, response, sha256, write_json
from ..runtime.history import materialize_history


def run(root, settings, tasks, project, limits, lessons=()):
    options = settings.get("engine_options", {})
    history_path = root.parent / "history.json"
    history = load_json(history_path) if history_path.is_file() else {}
    native = root / "workspace"
    initial = project / "SKILL.md"
    if history and any(row["harness_sha256"] != sha256(initial) for row in history.values()):
        raise ValueError("Historical records must match the initial WikiSkill Skill")
    shutil.copy2(initial, root / "initial-SKILL.md")
    task_file = root / "native-tasks.json"
    write_json(task_file, {split: tasks[split] for split in ("train", "validation")})
    product.start(
        native, tasks=task_file, skill=root / "initial-SKILL.md", project=project,
        rounds=options.get("rounds", 1), min_improvement=options.get("min_improvement", 0),
        direction=options.get("direction", "maximize"),
    )
    last_error = None
    while True:
        work = product.next_work(native)
        if work["phase"] == "complete" or not work.get("requests"):
            write_json(root / "native-report.json", product_views.report(native))
            if work["phase"] != "complete":
                detail = last_error or f"See {root / 'native-report.json'}"
                raise RuntimeError(f"WikiSkill {work['phase']}: {detail}")
            return "complete"
        request = work["requests"][0]
        request_id = request["id"]
        folder = root / "commands" / request_id
        workspace = folder / "workspace"
        shutil.copytree(project, workspace)
        phase = request["phase"]
        if request["kind"] == "task":
            target = workspace / ".agent-tune-skill.md"
            shutil.copy2(native / request["skill"]["file"], target)
            expected = target.read_bytes()
            historical = history.get(request["task_id"]) if phase == "train" and request["round"] == 1 else None
            execution = (
                materialize_history(historical, sha256(target), folder / "agent")
                if historical else invoke(
                    settings["agent_command"], {**request["task"], "harness_file": target.name},
                    workspace, folder / "agent", name="agent_command", limits=limits,
                    timeout=settings["timeout"],
                )
            )
            execution["load"] = harness_evidence(execution, expected)
            write_json(folder / "agent/execution.json", execution)
            if execution["status"] != "succeeded":
                last_error = f"agent_command {execution['status']}. See {execution['stderr']}"
                product.record(native, request_id, error=last_error)
                continue
            try:
                score = response(invoke(
                    settings["selection_command"],
                    {"task": request["task"], "output": read_text(execution["stdout"])},
                    workspace, folder / "scorer", name="selection_command", limits=limits,
                    timeout=settings["timeout"],
                ))
                product.record(
                    native, request_id, output=execution["stdout"], trace=execution["trace"],
                    score=score["score"], feedback=score.get("feedback", ""),
                    success=score.get("success"),
                )
            except (ValueError, RuntimeError, KeyError, TypeError) as exc:
                last_error = (
                    f"selection_command failed for {request_id}: {exc}. "
                    f"Input contains task and output only. See {folder / 'scorer'}"
                )
                # Invalid score values may already have been journaled by WikiSkill.
                if product.status(native)["phase"] != "needs_attention":
                    product.record(native, request_id, error=f"Scoring failed: {exc}")
            continue

        context = load_json(native / request["context_file"])
        for row in context["training_records"]:
            row["output_text"] = read_text(native / row["output"]["file"])
            if row["trace"]:
                row["trace_text"] = read_text(native / row["trace"]["file"])
        payload = {"role": phase, "context": context}
        # The maintainer writes the native Wiki, so approved Lessons go to the proposer only.
        if lessons and phase == "proposer":
            payload["approved_lessons"] = lessons
        result = response(invoke(
            settings["editor_command"], payload,
            workspace, folder / "editor", name="editor_command", limits=limits,
            timeout=settings["timeout"],
        ))
        if phase == "maintainer":
            target = folder / "patterns.json"
            write_json(target, result)
            product.learn(native, request_id, target)
        elif result.get("no_action"):
            product.propose(native, request_id, no_action=True, note=result.get("note", ""))
        else:
            target = folder / "SKILL.md"
            target.write_text(result["skill"], encoding="utf-8")
            product.propose(native, request_id, skill=target, note=result.get("note", ""))
