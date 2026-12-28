import json
import sys

p = json.load(sys.stdin)
c = p["context"]
if p["role"] == "maintainer":
    ids = [
        r["source_id"]
        for r in c["training_records"]
        if any(
            json.loads(line).get("after_terminal")
            for line in r["trace_text"].splitlines()
        )
    ]
    out = dict(
        patterns=[
            dict(name="Terminal", content="Stop on first terminal status.", sources=ids)
        ]
        if ids
        else []
    )
else:
    pat = c["wiki"].get("Terminal")
    out = (
        dict(
            skill="Poll pending jobs. " + pat["content"] + "\n",
            note="Remove confirmation after terminal status.",
            pattern_refs=[pat["source_id"]],
        )
        if pat
        else dict(no_action=True)
    )
print(json.dumps(out))
