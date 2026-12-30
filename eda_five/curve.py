"""Local metric implementation only. The caller supplies a monotonically increasing cost axis."""

import hashlib
import json
import subprocess
import time
import sys
from pathlib import Path


def curve(rows, budget, threshold=1):
    if not budget > 0:
        raise ValueError("positive budget required")
    prev = best = auc = 0
    first = hit = None
    last = None
    rollback = improved = 0
    for r in rows:
        t = r["cost"]
        if not prev <= t <= budget:
            raise ValueError("invalid cost")
        if r.get("infra"):
            raise ValueError("unscorable infrastructure event")
        auc += (t - prev) * best
        prev = t
        last = r["value"] if r["qualified"] else 0
        if r.get("earlier_layer_edit"):
            rollback += 1
            improved += int(last > best)
        if r["qualified"] and first is None:
            first = t
        if last >= threshold and hit is None:
            hit = t
        best = max(best, last)
    return dict(
        first_feasible=first,
        time_to_threshold=hit,
        best=best,
        final=last,
        auc=(auc + (budget - prev) * best) / budget,
        rollbacks=rollback,
        improving_rollbacks=improved,
        precision=improved / rollback if rollback else None,
    )


if __name__ == "__main__":
    rows = []
    t0 = time.perf_counter()
    # Locally authored credit_4 only. Cost unit = one invocation, B=3.
    for stage in ["credit_4_2", "credit_4_5", "credit_4_1"]:
        p = Path(sys.argv[1]) / "judge/proofs" / (stage + ".v")
        t = time.perf_counter()
        cmd = [
            "yosys",
            "-p",
            f"read_verilog {p.name}; prep -top top -flatten; sat -prove ok 1 -show a,b,s,y,g",
        ]
        x = subprocess.run(cmd, cwd=p.parent, capture_output=True, check=True, text=True)
        ok = "no model found: SUCCESS!" in x.stdout
        assert ok or "model found: FAIL!" in x.stdout
        rows.append(
            dict(
                stage=stage,
                cost=len(rows) + 1,
                command=cmd,
                sha=hashlib.sha256(p.read_bytes()).hexdigest(),
                elapsed_s=time.perf_counter() - t0,
                tool_s=time.perf_counter() - t,
                qualified=ok,
                value=int(ok),
                fee=0,
            )
        )
    assert curve(rows, 3)["auc"] == 1 / 3 and curve(rows, 3)["first_feasible"] == 2
    print(
        json.dumps(
            dict(scope="original RTL only", unit="tool calls", events=rows, metrics=curve(rows, 3)),
            indent=1,
        )
    )
