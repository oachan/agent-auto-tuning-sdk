"""Start the isolated container for one workbook operation."""

import base64
import json
import os
import subprocess
import tempfile
import uuid
from pathlib import Path

IMAGE = "agent-tune-spreadsheetbench"
CODE_SECONDS = 60
CONTAINER_SECONDS = 240


def docker(host, *args, **options):
    """Call Docker without the user's Docker settings or sign-ins, so read limits do not block it."""
    with tempfile.TemporaryDirectory() as empty:
        env = {**os.environ, "DOCKER_HOST": host, "DOCKER_CONFIG": empty}
        return subprocess.run(["docker", *args], env=env, capture_output=True, text=True, check=False, **options)


def encode(path):
    return base64.b64encode(Path(path).read_bytes()).decode()


def work(host, image, operation, workbook, **fields):
    """Run one operation. The container has no network, no mounts and no environment from the host."""
    name = f"agent-tune-{uuid.uuid4().hex}"
    request = {"operation": operation, "workbook": workbook, "timeout": CODE_SECONDS, **fields}
    try:
        done = docker(host, "run", "--rm", "-i", "--name", name, "--pull", "never", "--network", "none", "--read-only",
                      "--tmpfs", "/tmp:size=512m,mode=1777", "--cap-drop", "ALL", "--security-opt",
                      "no-new-privileges", "--memory", "2g", "--pids-limit", "256", "--cpus", "2", image,
                      input=json.dumps(request), timeout=CONTAINER_SECONDS)
    except subprocess.TimeoutExpired:
        docker(host, "rm", "-f", name)
        raise RuntimeError(f"The {operation} container passed {CONTAINER_SECONDS} seconds") from None
    if done.returncode:
        raise RuntimeError(f"The {operation} container failed (exit {done.returncode}): {done.stderr[-2000:]}")
    return json.loads(done.stdout)
