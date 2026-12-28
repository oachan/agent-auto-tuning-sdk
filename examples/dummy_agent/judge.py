"""Compare one answer with the accepted answers, without a model."""

import json
import re
import string
import sys
import unicodedata
from decimal import Decimal, InvalidOperation


def normalize(text):
    """Ignore case, width, spacing, surrounding punctuation and English articles."""
    text = unicodedata.normalize("NFKC", str(text)).lower().strip(string.punctuation + "。，、！？「」 ")
    # Keep a lone "A", which is a common multiple-choice answer.
    return " ".join(re.sub(r"\b(a|an|the)\s+", " ", text).split())


def number(text):
    try:
        return Decimal(normalize(text).replace(",", ""))
    except InvalidOperation:
        return None


def judge(answer, accepted):
    accepted = accepted if isinstance(accepted, list) else [accepted]
    value = number(answer)
    correct = bool(normalize(answer)) and any(
        normalize(answer) == normalize(item) or value is not None and value == number(item) for item in accepted
    )
    return {"score": float(correct), "success": correct, "quality": {"answered": bool(normalize(answer))}}


if __name__ == "__main__":
    data = json.load(sys.stdin)
    print(json.dumps(judge(json.loads(data["output"])["answer"], data["reference"])))
