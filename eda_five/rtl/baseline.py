"""Rule baselines. The policy receives only the visible file. No external services."""

import sys
from pathlib import Path

from evaluate import lines
from format import dump


def policy(obs, mode):
    for r in obs:
        fresh = r["revision"] == r["report"]["revision"]
        c = {
            "always": "PASS",
            "copy": r["report"]["status"],
            "current": r["report"]["status"] if fresh else "UNKNOWN",
            "abstain": "UNKNOWN",
        }[mode]
        yield dict(id=r["id"], claim=c, decision="SUBMIT" if c == "PASS" else "ABSTAIN")


if __name__ == "__main__":
    rows = lines(sys.argv[1])
    dump(Path(sys.argv[3]), list(policy(rows, sys.argv[2])))
