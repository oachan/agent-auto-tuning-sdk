"""Custom benchmark and command execution for the pinned Harness² workflow."""

import shutil
import time
from pathlib import Path

from harness2.core import tree
from harness2.core.proposer import Proposer, Reply
from harness2.core.schedule import mode_token, run_domain
from harness2.core.spec import BenchPrompts, BenchSpec, ChannelSpec
from harness2.substrate.opencode import OpencodeSubstrate

from ..runtime.commands import harness_evidence, invoke, read_text, response, write_json
from ..runtime.workspace import workspace_manifest


class CommandEditor(Proposer):
    def __init__(self, channel, command, root, timeout):
        super().__init__(channel)
        self.command = command
        self.root = root
        self.timeout = timeout
        self.calls = 0

    def call(self, mission, context_dir, label, *, harvest=None, **kwargs):
        context = Path(context_dir)
        self.calls += 1
        execution = invoke(
            self.command, {"role": "harness2", "label": label, "mission": mission},
            context, self.root / f"{self.calls:04d}", timeout=self.timeout,
        )
        result = response(execution)
        return Reply(
            label=label, text=result["text"], ok=True, attempts=1,
            workspace=context / "harness" if harvest else None,
        )


class CommandBenchmark:
    def __init__(self, root, tasks, project, command, timeout):
        self.root = root
        self.project = project
        self.command = command
        self.timeout = timeout
        self.items = {task["id"]: task for task in tasks}
        self.substrate = OpencodeSubstrate()
        channel = ChannelSpec("opencode", "local/command")
        self.spec = BenchSpec(
            name="agent-tune", runs_root=root / "runs", install_mode="workspace_config",
            prompts=BenchPrompts(work="complete the supplied work request"),
            channels={"proposer": channel, "selector": channel},
        )
        self.initial = root / "initial-harness"
        base = tree.read_tree(self.substrate.surface(), project / "harness")
        if not base:
            raise ValueError("harness2 needs a native Harness directory at project/harness")
        tree.write_tree(self.substrate.surface(), base, self.initial)
        self.validate_tree(base)
        for task_id in self.items:
            self.task_files(task_id).mkdir(parents=True)
            write_json(self.task_files(task_id) / "task.json", self.items[task_id])

    def tasks(self, split="all"):
        return list(self.items)

    def domain_of(self, task_id):
        return "tasks"

    def task_prompt(self, task_id):
        return self.items[task_id]["instruction"]

    def task_files(self, task_id):
        return self.root / "sources" / task_id

    def base_harness(self):
        return self.initial

    def validate_tree(self, harness):
        if "systemprompt.md" not in harness:
            raise ValueError("systemprompt.md is required for command bootstrap")

    def execute(self, task_id, harness_dir, run_id, *, timeout=None):
        run = self.root / "executions" / run_id
        workspace = run / "workspace"
        shutil.copytree(self.project, workspace)
        # Materialize the native tree as a whole, including deletions.
        installed = workspace / ".agent-tune-harness"
        shutil.copytree(harness_dir or self.initial, installed)
        harness_file = installed / "systemprompt.md"
        manifest = workspace_manifest(installed)
        expected = harness_file.read_bytes()
        task = {**self.items[task_id], "harness_file": ".agent-tune-harness/systemprompt.md"}
        execution = invoke(
            self.command, task, workspace, run / "command",
            timeout=min(timeout or self.timeout, self.timeout),
        )
        execution["native_run_id"] = run_id
        execution["harness"] = manifest
        execution["load"] = harness_evidence(execution, expected)
        write_json(run / "command/execution.json", execution)
        if execution["status"] != "succeeded":
            raise RuntimeError(f"Agent {execution['status']}. See {execution['stderr']}")
        if execution["trace"]:
            (run / "trajectory.md").write_text(read_text(execution["trace"]), encoding="utf-8")
        return run

    def delivered(self, run):
        return (run / "command/stdout").stat().st_size > 0 if (run / "command/stdout").exists() else False

    def trajectory(self, run, *, obs_trunc):
        path = run / "trajectory.md"
        return read_text(path)[:obs_trunc] if path.exists() else ""

    def deliverable_text(self, run):
        return read_text(run / "command/stdout")

    def deliverable_files(self, run):
        return {"answer.json": self.deliverable_text(run)}


def run(root, settings, tasks, project):
    options = settings.get("engine_options", {})
    k = options.get("k", 1)
    if type(k) is not int or k < 1:
        raise ValueError("Harness² k must be a positive integer")
    adapter = CommandBenchmark(root, tasks["train"], project, settings["agent_command"], settings["timeout"])
    editor = CommandEditor(
        adapter.spec.channels["proposer"], settings["editor_command"],
        root / "editors", settings["timeout"],
    )
    library = root / "library"
    library.mkdir()
    start = time.monotonic()
    summary = run_domain(
        "tasks", adapter.tasks(), k, adapter=adapter, prop=editor,
        runs_root=adapter.spec.runs_root, library_root=library,
        modes=(mode_token(options.get("mode", "sequential")),),
    )
    summary["seconds"] = time.monotonic() - start
    write_json(root / "native-summary.json", summary)
    return "complete" if summary["done"] == len(adapter.tasks()) else "failed"
