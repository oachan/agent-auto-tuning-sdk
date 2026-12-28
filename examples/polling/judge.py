import json
import sys

p = json.load(sys.stdin)
events = [json.loads(x) for x in p["execution"]["trace_jsonl"].splitlines()]
polls = [e for e in events if e["event"] == "poll"]
states = p["task"]["input"]["states"]
if "reference" in p and p["reference"] is not None:
    status, n = p["reference"]
else:
    n = next(
        (i for i, s in enumerate(states, 1) if s in ("done", "failed")), len(states)
    )
    status = states[n - 1]
correct = json.loads(p["output"])["status"] == status
good = correct and [e["status"] for e in polls] == states[:n] and len(polls) == n
print(
    json.dumps(
        dict(
            score=int(good),
            success=good,
            quality=dict(correct=correct),
            behavior=dict(calls=len(polls), expected=n),
            evidence_refs=[
                dict(run_id=e["run_id"], step_id=e["step_id"]) for e in polls
            ],
        )
    )
)
