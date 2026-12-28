"""Score a converted page without a model."""

import json
import posixpath
import re
import sys
from urllib.parse import unquote

LINK = re.compile(r"(\]\()([^)\s]+)(\))")
NOTION = re.compile(r"https://(?:app\.|www\.)?notion\.(?:so|com|site)/")


def _target(link, path):
    """Treat equivalent spellings of one relative path as equal."""
    if re.match(r"[a-z]+:|#", link):
        return link
    file, mark, anchor = link.partition("#")
    return posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(file))) + mark + anchor


def judge(output, expected, path, source):
    links, wanted, given = ([match[1] for match in LINK.findall(text)] for text in (output, expected, source))
    text_kept = LINK.sub("](LINK)", output).strip() == LINK.sub("](LINK)", expected).strip()
    missed = wrong = 0
    if len(links) == len(wanted):
        for actual, want, original in zip(links, wanted, given):
            if _target(actual, path) == _target(want, path):
                continue
            if actual == original and original != want:
                missed += 1
            else:
                wrong += 1
    converted = sum(original != want for original, want in zip(given, wanted))
    success = text_kept and len(links) == len(wanted) and not missed and not wrong
    return {
        "score": float(success), "success": success,
        "quality": {"links_to_convert": converted, "missed": missed, "wrong": wrong,
                    "link_count_kept": len(links) == len(wanted), "other_content_kept": text_kept},
        "behavior": {},
    }


if __name__ == "__main__":
    data = json.load(sys.stdin)
    reference, task = data["reference"], data["task"]["input"]
    print(json.dumps(judge(json.loads(data["output"])["page"], reference["page"], task["path"], task["page"])))
