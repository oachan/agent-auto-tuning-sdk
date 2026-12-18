"""Create and run a reproducible command-based Agent experiment."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .experiment import run_experiment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    agent = Path(__file__).with_name("demo_agent.py").resolve()

    with TemporaryDirectory() as fixture_dir:
        fixture = Path(fixture_dir)
        workspace = fixture / "agent"
        (workspace / "knowledge").mkdir(parents=True)
        (workspace / "harness.json").write_text(
            '{"version": "baseline-v1", "opening": "Hello."}\n', encoding="utf-8",
        )
        (workspace / "knowledge/support.json").write_text(
            '{"hours": "Support is open 09:00–18:00.", "cases": 0}\n',
            encoding="utf-8",
        )
        candidate = fixture / "candidate.json"
        candidate.write_text(
            '{"version": "candidate-v2", "opening": "Thanks for reaching out."}\n',
            encoding="utf-8",
        )

        experiment = run_experiment(
            [sys.executable, str(agent)],
            {"ticket": "hours-1", "question": "When is support open?"},
            workspace, candidate, args.output_dir,
        )

    report_path = experiment / "report.json"
    print(report_path)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    passed = report["source_preserved"] and all(
        run["status"] == "succeeded" and run["harness_verification"] == "confirmed"
        for run in report["runs"].values()
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
