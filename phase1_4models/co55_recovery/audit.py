"""Independently reconcile checkpoint, old public/private tool trace and restored DB."""

import base64
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def read(p):
    return json.loads(p.read_bytes())


def sha(b):
    return hashlib.sha256(b).hexdigest()


def check(root, dest, test):
    if not __debug__:
        raise RuntimeError("enable assertions")
    with TemporaryDirectory() as tmp:
        subprocess.run(
            [
                sys.executable,
                "-B",
                str(Path(__file__).with_name("recover.py")),
                str(root),
                tmp,
            ],
            check=True,
        )
        for name in ["A.json", "B.json", "B.point", "probe.tcl"]:
            assert (dest / name).read_bytes() == (Path(tmp) / name).read_bytes()
    assert not (dest / "A.point").exists()
    for arm in "AB":
        meta = read(dest / (arm + ".json"))
        attempt = root / "attempts" / meta["identity"]["attempt"]
        entries = list(
            map(json.loads, (attempt / "private-tools.jsonl").read_bytes().splitlines())
        )
        public = [
            r
            for r in map(
                json.loads, (attempt / "public.jsonl").read_bytes().splitlines()
            )
            if r["type"] == "tool"
        ]
        for idx, e in enumerate(public):
            cmd, res = entries[idx * 2 : idx * 2 + 2]
            assert cmd["event"] == "start" and res["event"] == "result"
            result = dict(
                exit=res["exit"],
                stdout=res["stdout"][-60000:],
                stderr=res["stderr"][-60000:],
            )
            assert (
                sha(json.dumps(result, ensure_ascii=False).encode())
                == e["result_sha256"]
            )
        assert not read(root / arm / "budget.json")["inflight_micro"]
        assert (
            read(attempt / "trial/isolation.json")["context_sha256"]
            == read(next((root / "cal/raw/trials").glob("gcd-noop-*/isolation.json")))[
                "context_sha256"
            ]
        )
    subprocess.run(
        ["sha256sum", "--quiet", "-c", "RAW_SHA256SUMS"], cwd=test, check=True
    )
    proof = read(test / "raw/verified.json")
    assert proof["posts"] == 0 and not proof["official"] and proof["network"] == "none"
    assert (
        proof["simulation"]
        and proof["new_container"]
        and proof["identity"] == meta["identity"]
    )
    assert (
        proof["checkpoint"]
        == meta["point_sha256"]
        == sha((dest / "B.point").read_bytes())
    )
    blob = (test / "raw/restart.point").read_bytes()
    assert sha(blob) == proof["restart_sha256"]
    doc = json.loads(blob)
    assert (
        doc["identity"] == meta["identity"]
        and doc["progress"]["diagnostic"]
        and not doc["allow_post"]
    )
    files = {
        k: sha(base64.b64decode(v, validate=True)) for k, v in doc["files"].items()
    }
    assert files.pop("out/recovery_probe.odb") == proof["diagnostic_db_sha256"]
    assert files == meta["members"] and len(files) == 9
    assert b"ALL TESTS PASSED" in (test / "raw/simulation.log").read_bytes()
    assert (
        proof["instances"] > 0
        and ("RECOVERED gcd " + str(proof["instances"]))
        in (test / "raw/readback.log").read_text().splitlines()
    )
    print("INDEPENDENT_RESTORE_OK", len(files), proof["instances"])


def live(z):
    vm = z / "dry1"
    assert not list((z / "attempts").iterdir())
    row = read(vm / "boundary-1.json")
    binding = read(vm / "binding.json")
    assert (
        row["attempt"] == binding["attempt"] and row["fixture"] and not row["in_flight"]
    )
    assert (
        row["completed_requests"] == 1
        and row["latest_body"] == read(vm / "result-1.json")["body_sha256"]
    )
    assert row["usage_micro"] == read(vm / "result-1.json")["booked_micro"]
    assert read(vm / "paused-1.json") == {"attempt": row["attempt"]}
    assert read(vm / "resume-1.json") == {
        k: row[k] for k in ("tool", "attempt", "point")
    }
    p = vm / "raw/attempts" / row["attempt"]
    index = read(p / "recovery/latest.json")
    assert (
        index["identity"]["attempt"] == row["attempt"]
        and index["point"] == row["point"]
    )
    for k, v in index["identity"].items():
        if k not in ("image", "context"):
            assert binding["start"][k] == v
    raw = (p / "recovery" / (row["point"] + ".point")).read_bytes()
    assert sha(raw) == row["point"]
    point = json.loads(raw)
    assert (
        index["progress"] == point["progress"]
        and index["identity"] == point["identity"]
    )
    assert point["progress"]["completed_tools"] == 1
    assert point["progress"]["tools_sha256"] == sha(
        (p / "private-tools.jsonl").read_bytes()
    )
    assert base64.b64decode(point["files"]["tb/restart.txt"]) == b"dry-ok"
    assert not (p / "recovery/pending.json").exists() and not list(
        (p / "recovery").glob("error-*.json")
    )
    assert read(vm / "closed.json")["requests"] == 2
    log = (z / "dry1.log").read_text()
    assert (
        log.index("PAUSED_AFTER_TOOL")
        < log.index("RESUMED_AFTER_TOOL")
        < log.rindex("LOCAL ")
    )
    print("LIVE_BOUNDARY_PAUSE_RESUME_OK", row["tool"])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("enable assertions")
    if len(sys.argv) == 2:
        live(Path(sys.argv[1]))
    else:
        check(*map(Path, sys.argv[1:]))
