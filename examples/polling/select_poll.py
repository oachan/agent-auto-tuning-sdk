import json
import sys

p = json.load(sys.stdin)
states = p["task"]["input"]["states"]
i = next((i for i, s in enumerate(states, 1) if s != "pending"), len(states))
print(
    json.dumps(
        dict(
            score=float(json.loads(p["output"]) == dict(status=states[i - 1], calls=i))
        )
    )
)
