#!/usr/bin/env python3
"""Sandbox entrypoint: copy PREDICTED.json to /output/PREDICTED.json.

The live bot (bot.py) runs outside the sandbox on the entrant's machine;
nothing else written here is scored. Byte-identical across runs.
"""

import shutil
from pathlib import Path


def main():
    here = Path(__file__).resolve().parent
    source = here / "PREDICTED.json"
    if not source.exists():
        source = Path("/bot/PREDICTED.json")
    target_dir = Path("/output")
    if not target_dir.exists():
        target_dir = here / "output"
        target_dir.mkdir(exist_ok=True)
    shutil.copyfile(source, target_dir / "PREDICTED.json")


if __name__ == "__main__":
    main()
