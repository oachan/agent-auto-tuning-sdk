"""Download and verify pinned native engine checkouts."""

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ENGINES = {
    "harness2": ("6868817518876de8fd170c6a8354daca273b6191", "harness2", ".",
                 "https://github.com/google-research/harness2.git"),
    "wikiskill": ("da6984caca09d5f81b2336cf3067b59c0c18bb1e", "wikiskill", "src",
                  "https://github.com/Stahl-G/wikiskill.git"),
}


def verify_checkout(engine, source):
    revision, _, _, _ = ENGINES[engine]
    for command, expected in ((["rev-parse", "HEAD"], revision), (["status", "--porcelain"], "")):
        actual = subprocess.check_output(["git", "-C", str(source), *command], text=True)
        if actual.strip() != expected:
            raise ValueError(f"Use a clean {engine} checkout at {revision}")
    return revision


def install_engine(engine, directory):
    revision, _, _, url = ENGINES[engine]
    directory = directory.absolute()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / engine
    if target.exists():
        verify_checkout(engine, target)
        return target
    with TemporaryDirectory(dir=directory) as temp:
        clone = Path(temp) / "checkout"
        subprocess.run(["git", "init", "--quiet", str(clone)], check=True)
        for command in (["remote", "add", "origin", url],
                        ["fetch", "--quiet", "--depth", "1", "origin", revision],
                        ["checkout", "--quiet", "--detach", revision]):
            subprocess.run(["git", "-C", str(clone), *command], check=True)
        verify_checkout(engine, clone)
        clone.rename(target)
    return target
