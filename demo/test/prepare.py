"""Makes what check.sh needs in the folder given: the made-up packs, and truths for every pack."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent


def run(*arguments: str) -> None:
    subprocess.run([sys.executable, *arguments], check=True, stdout=subprocess.DEVNULL, cwd=DEMO)


def main() -> None:
    work = Path(sys.argv[1])
    run("make_truth.py", "--pack", str(DEMO / "packs" / "invented"), "--out", str(work / "truth-invented"))
    for name, options in (("tiny", ["--tiny"]), ("made-up", ["--seed", "49"])):
        run("make_pack.py", *options, "--out", str(work / name))
        run("make_truth.py", "--pack", str(work / name), "--out", str(work / f"truth-{name}"))


if __name__ == "__main__":
    main()
