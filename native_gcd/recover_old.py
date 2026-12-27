"""Apply the same B read/write tests in an independent TCG workspace."""

import sys
import uuid
from pathlib import Path

from bench import probe
from controls import build, say, stage


def main():
    src, out, archive = [Path(x).resolve() for x in sys.argv[1:4]]
    task = out / "work/gcd"
    stage(src, task)
    # Allow the pinned cache. This build only prepares the B probe and is not a sample.
    image = build(out, task, "p13a-recovery:" + uuid.uuid4().hex[:12], 2)
    for index in range(1, 4):
        probe(out, image, index, "recovery", archive)
    say("RECOVERY_DONE")


if __name__ == "__main__":
    main()
