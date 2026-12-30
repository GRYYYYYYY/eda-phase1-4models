"""Compare two frozen prediction ledgers after enforcing the same caps. No model calls."""

import json
import sys
from pathlib import Path

from evaluate import dataset, lines, score, unique


def compare(root, split, left, right):
    o, m, pairs = dataset(root, split)
    arms = []
    summaries = []
    for f in (left, right):
        rows = lines(f)
        pred = unique(rows)
        if set(pred) != set(o):
            raise ValueError("require a ledger for every ID, including unattempted")
        clean = []
        for k, x in pred.items():
            if (
                set(x) != {"id", "caps", "used", "answer", "seed"}
                or x["caps"] != o[k]["budget"]
                or set(x["used"]) != set(x["caps"])
            ):
                raise ValueError("budget mismatch")
            if any(type(v) != int or not 0 <= v <= x["caps"][key] for key, v in x["used"].items()):
                raise ValueError("over budget")
            if x["answer"] is not None:
                if (
                    x["used"]["candidates"] != 1
                    or "id" in x["answer"]
                    or x["used"]["edits"] != int("rhs" in x["answer"])
                ):
                    raise ValueError("cost mismatch")
                clean.append(dict(x["answer"], id=k))
        measured = {}
        summaries.append(score(root, split, clean, measured)["all"])
        arms.append((pred, measured))
    if any(arms[0][0][k]["seed"] != arms[1][0][k]["seed"] for k in o):
        raise ValueError("different seeds")
    families = {}
    for k in m:
        a, b = [int(res.get(k, {}).get("status") == "PASS") for _, res in arms]
        f = families.setdefault(m[k]["family"], dict(n=0, wins=0, losses=0))
        f["n"] += 1
        f["wins"] += int(b > a)
        f["losses"] += int(b < a)
    return dict(
        left=summaries[0],
        right=summaries[1],
        families=families,
        net_right=sum(f["wins"] - f["losses"] for f in families.values()),
    )


if __name__ == "__main__":
    _, root, split, l, r = sys.argv
    print(json.dumps(compare(Path(root), split, l, r), indent=1))
