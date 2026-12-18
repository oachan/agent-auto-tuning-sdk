"""A local Agent command that loads a Harness and answers a support task."""

import hashlib
import json
import os
import sys
from pathlib import Path


def main():
    task = json.load(sys.stdin)
    raw_harness = Path("harness.json").read_bytes()
    harness = json.loads(raw_harness)
    knowledge_path = Path("knowledge/support.json")
    knowledge = json.loads(knowledge_path.read_text(encoding="utf-8"))
    run_id = os.environ["AGENT_TUNE_RUN_ID"]

    if task.get("simulate") == "failure":
        print("Support service unavailable", file=sys.stderr)
        return 7

    with Path(os.environ["AGENT_TUNE_TRACE_PATH"]).open("w", encoding="utf-8") as trace:
        if task.get("simulate") != "missing_evidence":
            json.dump({
                "event": "harness_loaded",
                "run_id": run_id,
                "step_id": "load-harness",
                "version": harness["version"],
                "sha256": hashlib.sha256(raw_harness).hexdigest(),
            }, trace)
            trace.write("\n")
        json.dump({
            "event": "support_response",
            "run_id": run_id,
            "step_id": "answer-task",
        }, trace)
        trace.write("\n")

    reply = f"{harness['opening']} {knowledge['hours']}"
    print(json.dumps({
        "ticket": task["ticket"],
        "answer": reply,
        "prior_cases": knowledge["cases"],
    }, ensure_ascii=False))
    knowledge["cases"] += 1
    knowledge_path.write_text(json.dumps(knowledge), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
