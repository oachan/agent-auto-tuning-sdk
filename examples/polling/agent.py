import hashlib
import json
import os
import sys
from pathlib import Path

p = json.load(sys.stdin)
h = Path(p["harness_file"])
run = os.environ["AGENT_TUNE_RUN_ID"]
events = [
    dict(
        event="harness_loaded",
        step_id="load",
        run_id=run,
        sha256=hashlib.sha256(h.read_bytes()).hexdigest(),
    )
]
seen = False
for i, state in enumerate(p["input"]["states"], 1):
    events.append(
        dict(
            event="poll", step_id=str(i), run_id=run, status=state, after_terminal=seen
        )
    )
    if seen or (
        state != "pending" and "Stop on first terminal status." in h.read_text()
    ):
        break
    seen = state != "pending"
Path(os.environ["AGENT_TUNE_TRACE_PATH"]).write_text(
    "".join(json.dumps(e) + "\n" for e in events)
)
print(json.dumps(dict(status=state, calls=i)))
