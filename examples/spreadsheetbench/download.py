"""Download SpreadsheetBench Verified and the official evaluator, then build the container image.

The dataset is CC BY-SA 4.0. Keep it outside the repository.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from container import IMAGE

COMMIT = "49b73a94775fb489063f60ca1865e3a650079a79"
SOURCE = f"https://raw.githubusercontent.com/RUCKBReasoning/SpreadsheetBench/{COMMIT}"
FILES = {
    "data/spreadsheetbench_verified_400.tar.gz": "10ef893dd29cb13ab97143ea787e68cdc9574a13873ab9a54e50b31dc03fc949",
    "evaluation/evaluation.py": "4ae77cee8df01d1f34684fceab972810d696886533d33be2e89373de6b4d3de3",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    directory = parser.parse_args().directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        target = directory / Path(name).name
        if not target.is_file():
            with urllib.request.urlopen(f"{SOURCE}/{name}", timeout=60) as response:
                target.write_bytes(response.read())
        if hashlib.sha256(target.read_bytes()).hexdigest() != expected:
            raise SystemExit(f"Unexpected content: {target}. Remove it and download again")
    with tarfile.open(directory / "spreadsheetbench_verified_400.tar.gz") as archive:
        archive.extractall(directory, filter="data")
    with tempfile.TemporaryDirectory() as folder:
        context = Path(folder)
        for source in (*(Path(__file__).parent / "sandbox").iterdir(), directory / "evaluation.py"):
            if source.is_file():
                shutil.copy2(source, context)
        subprocess.run(["docker", "build", "--quiet", "--tag", IMAGE, str(context)], check=True)
    print(json.dumps({"dataset": str(directory / "spreadsheetbench_verified_400"), "image": IMAGE}))


if __name__ == "__main__":
    main()
