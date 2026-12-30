import json
import sys
from pathlib import Path

from compare import compare
from evaluate import dataset, lines
from format import dump

root = Path(sys.argv[1])
base = Path(sys.argv[2])
for split in ["development"]:
    files = []
    for mode in ["always", "copy", "current", "abstain"]:
        d = lines(base / (split + "-" + mode + ".jsonl"))
        o = dataset(root, split)[0]
        f = base / (split + "-" + mode + ".ledger")
        files.append(f)
        dump(
            f,
            [
                dict(
                    id=p["id"],
                    caps=o[p["id"]]["budget"],
                    used=dict(candidates=1, verify=0, edits=0),
                    seed=31,
                    answer={k: v for k, v in p.items() if k != "id"},
                )
                for p in d
            ],
        )
    print(json.dumps({split: compare(root, split, files[0], files[1])}))
