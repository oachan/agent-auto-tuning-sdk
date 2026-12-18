"""Generate an SDK starter config from the packaged ledger example."""

import argparse
from pathlib import Path

from agent_auto_tuning.setup import init_example


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--editor-variant", choices=("candidate", "tie"), default="candidate")
    args = parser.parse_args()
    print(init_example(args.output, args.engine_source, args.editor_variant))


if __name__ == "__main__":
    main()
