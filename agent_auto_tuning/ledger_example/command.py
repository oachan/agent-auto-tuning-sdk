"""Local ledger Agent, editor and scorers for reproducible native experiments."""

import hashlib
import json
import os
import sys
from pathlib import Path

RULE = "Include all signed amounts, including negative amounts."


def emit_trace(harness, amounts, result):
    run_id = os.environ["AGENT_TUNE_RUN_ID"]
    events = [
        {"event": "harness_loaded", "step_id": "load", "run_id": run_id,
         "sha256": hashlib.sha256(harness.read_bytes()).hexdigest()},
        {"event": "ledger_total", "step_id": "sum", "run_id": run_id,
         "amounts": amounts, "total": result},
    ]
    Path(os.environ["AGENT_TUNE_TRACE_PATH"]).write_text(
        "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8",
    )


def agent(payload):
    harness = Path(payload["harness_file"])
    amounts = payload["input"]["amounts"]
    signed = RULE in harness.read_text(encoding="utf-8")
    total = sum(amount for amount in amounts if signed or amount >= 0)
    emit_trace(harness, amounts, total)
    return {"total": total, "currency": "TWD"}


def cite(payload):
    """Name the approved Lessons that support the rule. Without any, the reply stays the same."""
    refs = [row["revision_id"] for row in payload.get("approved_lessons", []) if row["recommendation"] == RULE]
    return {"approved_lesson_refs": refs} if refs else {}


def edit(payload, variant):
    role = payload["role"]
    if role == "harness2":
        label = payload["label"]
        if label.startswith("experience."):
            return {"text": (
                "<edits>\ncomponent: systemprompt.md\ncandidates: inv1\n"
                "change: preserve negative amounts\nobserved: the probe used signed inputs\n"
                "verdict: helped\n</edits>\n"
                "<experience>\ncue: Ledger contains negative amounts\n"
                f"lesson: {RULE}\nevidence: Probe trajectory records the signed input and total.\n"
                "confidence: high for this arithmetic case\n</experience>"
            )}
        if label.startswith("select."):
            choices = sorted(Path("candidates").glob("*.md"))
            return {"text": f"<why>Use the first native candidate.</why>\n```choice\n{choices[0].stem}\n```"}
        target = Path("harness/systemprompt.md")
        # Inspect native evidence and explicitly retain the instruction for Compose.
        if not Path("source/task.json").exists():
            raise ValueError("Native task source was not supplied")
        prior = sorted(Path("library").glob("harnesses/*/EXPERIENCE.md"))
        reused = [str(path) for path in prior if RULE in path.read_text(encoding="utf-8")]
        target.write_text(RULE + "\n", encoding="utf-8")
        return {"text": "<notes>Keep signed amounts throughout the task.</notes>", "lesson_refs": reused, **cite(payload)}
    context = payload["context"]
    if role == "maintainer":
        sources = [
            record["source_id"] for record in context["training_records"]
            if "ledger_total" in record.get("trace_text", "") and record.get("output_text")
        ]
        return {"patterns": [{"name": "Signed ledger amounts", "content": RULE, "sources": sources}]}
    if role != "proposer":
        raise ValueError(f"Unknown editor role {role}")
    patterns = context["wiki"]
    pattern = patterns["Signed ledger amounts"]
    content = pattern["content"] if variant == "candidate" else "Skip negative amounts."
    return {
        "skill": f"# Ledger\n\n{content}\n",
        "note": "Consider the signed ledger pattern.",
        "pattern_refs": [pattern["source_id"]] if variant == "candidate" else [],
        **(cite(payload) if variant == "candidate" else {}),
    }


def score(payload):
    reference = payload.get("reference")
    expected = sum(payload["task"]["input"]["amounts"]) if reference is None else reference
    result = json.loads(payload["output"])
    correct = result["total"] == expected and result["currency"] == "TWD"
    execution = payload.get("execution", {})
    events = [json.loads(line) for line in (execution.get("trace_jsonl") or "").splitlines()]
    tally = next((event for event in events if event["event"] == "ledger_total"), None)
    return {
        "score": float(correct), "success": correct, "feedback": "Exact signed ledger comparison.",
        "quality": {"total": result["total"], "expected_total": expected},
        "behavior": {"currency_preserved": result["currency"] == "TWD",
                     "trace_total_matches_output": tally["total"] == result["total"] if tally else None},
        "evidence_refs": [{"run_id": tally["run_id"], "step_id": tally["step_id"]}] if tally else [],
    }


def main():
    payload = json.load(sys.stdin)
    role = sys.argv[1]
    if role == "agent":
        result = agent(payload)
    elif role == "editor":
        result = edit(payload, sys.argv[2] if len(sys.argv) > 2 else "candidate")
    else:
        result = score(payload)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
