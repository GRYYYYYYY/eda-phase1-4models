"""Host only. Keep funds, network scope, native context and official clock unchanged."""

import json
import re
import time
from pathlib import Path


def write(p, row):
    with p.open("x") as f:
        json.dump(row, f, sort_keys=True)
        f.flush()
        import os

        os.fsync(f.fileno())


def boundary(folder, req, attempt, prior, account, fixture=False):
    n = req["tool"]
    sha = req["point"]
    if (
        req["attempt"] != attempt
        or type(n) is not int
        or n < 1
        or sha is not None
        and not re.fullmatch("[0-9a-f]{64}", sha)
        or account.inflight
        or not prior
        or n > sum(len(r["tools"]) for r in prior)
    ):
        raise ValueError("not a settled boundary")
    path = folder / f"boundary-{n}.json"
    if not path.exists():
        if n > 1 and not (folder / f"boundary-{n - 1}.json").exists():
            raise ValueError("gap")
        write(
            path,
            dict(
                attempt=attempt,
                tool=n,
                point=sha,
                ts=time.time(),
                completed_requests=len(prior),
                in_flight=0,
                usage_micro=account.used,
                slot_usage_micro=account.slot_used,
                latest_body=prior[-1]["body_sha256"],
                fixture=fixture,
            ),
        )
        print("CHECKPOINT" if sha else "CHECKPOINT_FAILED", n, flush=True)
    state = json.loads(path.read_bytes())
    if (
        state["attempt"],
        state["tool"],
        state["point"],
        state["completed_requests"],
    ) != (attempt, n, sha, len(prior)):
        raise ValueError("changed boundary")
    if sha is None:
        return False
    flag = folder / "pause.json"
    hold = folder / f"paused-{n}.json"
    release = folder / f"resume-{n}.json"
    if not hold.exists() and flag.exists():
        info = json.loads(flag.read_bytes())
        if info != {"attempt": attempt}:
            raise ValueError("wrong pause target")
        flag.rename(hold)
        print("PAUSED_AFTER_TOOL", n, flush=True)
    if not hold.exists():
        return False
    if not release.exists():
        return True
    if json.loads(release.read_bytes()) != dict(attempt=attempt, tool=n, point=sha):
        raise ValueError("wrong release")
    print("RESUMED_AFTER_TOOL", n, flush=True)
    return False


def control(folder, action):
    attempt = json.loads((folder / "binding.json").read_bytes())["attempt"]
    if any(
        (folder / name).exists()
        for name in ["closed.json", "stopped.json", "check-disk.log"]
    ):
        raise ValueError("no live session")
    if action == "pause":
        dest = folder / "pause.json"
        data = dict(attempt=attempt)
    elif action == "resume":
        candidates = [int(p.stem.split("-")[1]) for p in folder.glob("paused-*.json")]
        n = max(candidates)
        state = json.loads((folder / f"boundary-{n}.json").read_bytes())
        if state["in_flight"] or not state["point"] or state["attempt"] != attempt:
            raise ValueError("not resumable")
        dest = folder / f"resume-{n}.json"
        data = dict(attempt=attempt, tool=n, point=state["point"])
    else:
        raise ValueError("unknown control")
    import os
    import tempfile

    with tempfile.TemporaryDirectory(dir=folder) as d:
        tmp = Path(d) / "signal"
        write(tmp, data)
        os.link(tmp, dest)


if __name__ == "__main__":
    import sys

    control(Path(sys.argv[1]), sys.argv[2])
