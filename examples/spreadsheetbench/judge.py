"""Run the submitted code in a fresh container, then score the workbook in another one.

Usage: judge.py DOCKER_HOST IMAGE
The code never shares a container with the reference answer.
"""

import json
import sys

from container import encode, work


def judge(host, image, code, reference):
    result = work(host, image, "run", encode(reference["workbook"]), code=code)
    if result["error"]:
        return {"score": 0.0, "success": False, "feedback": result["error"], "quality": {"code_ran": False}}
    verdict = work(host, image, "score", result["workbook"], golden=encode(reference["golden"]),
                   instruction_type=reference["instruction_type"], answer_position=reference["answer_position"])
    return {"score": float(verdict["correct"]), "success": verdict["correct"], "feedback": verdict["reason"],
            "quality": {"code_ran": True}}


if __name__ == "__main__":
    data = json.load(sys.stdin)
    print(json.dumps(judge(*sys.argv[1:3], json.loads(data["output"])["answer"], data["reference"]),
                     ensure_ascii=False))
