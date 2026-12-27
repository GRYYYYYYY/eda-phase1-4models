"""Bind the historical records to their own raw file list; don't apply their measurements to future designs."""

import copy
import hashlib
import json
import re
import sys
import tarfile
from pathlib import Path

from evidence import verify_series

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_gcd"))
import compare
import layout


def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def reference(d, run):
    doc = json.loads((d / "inputs/B/manifest.json").read_text())
    tar = d / "inputs/B/workspace.tar"
    assert sha(tar) == doc["archive"]
    with tarfile.open(tar, "r:") as stream:
        members = stream.getmembers()
        assert len(members) == len(doc["files"]) and all(f.isfile() for f in members)
        actual_files = {
            m.name: hashlib.sha256(stream.extractfile(m).read()).hexdigest() for m in members
        }
        assert actual_files == doc["files"]
    entries = {}
    for env in ("native", "tcg"):
        base = d / "native2/series"
        flow = (base if env == "native" else d / "micro/trial2/raw/run") / f"flow{run}"
        b = (base if env == "native" else d / "recovery/trial1/raw/run") / f"recovery{run}"
        for directory, kind in [(b, "recovery"), (flow, "flow")]:
            events = {
                x["stage"]: x
                for x in map(json.loads, (directory / "events.jsonl").read_text().splitlines())
            }
            for stage, row in events.items():
                if row.get("observations"):
                    raw = (directory / (stage + ".log")).read_text(errors="replace").splitlines()
                    assert all(line in raw for line in row["observations"])
            if kind == "recovery":
                assert events["verified"]["continued"] == sha(b / "continued.odb")
            else:
                assert all(
                    sha(flow / name) == digest
                    for name, digest in events["checksums"]["files"].items()
                )
        rtl = (flow / "rtl.log").read_text()
        transactions = int(re.search(r"PASS transactions=(\d+)", rtl)[1])
        entries[env, "flow", "rtl", run] = dict(transactions=transactions)
        entries[env, "flow", "gds", run] = layout.inspect(flow / "route.gds")
        entries[env, "flow", "sta", run] = {}
        entries[env, "recovery", "continue_b", run] = {}
        for kind, folder, stages, path, anchor, actual in [
            (
                "flow",
                flow,
                ["tcl_odb", "python_odb"],
                "out/probe/route.odb",
                sha(flow / "route.odb"),
                sha(flow / "recovery/out/probe/route.odb"),
            ),
            (
                "recovery",
                b,
                ["read_b", "odb_builtin_b"],
                "app/out/3_grt.odb",
                doc["files"]["app/out/3_grt.odb"],
                actual_files["app/out/3_grt.odb"],
            ),
            (
                "recovery",
                b,
                ["reload_b"],
                "continued.odb",
                sha(b / "continued.odb"),
                sha(b / "continued.odb"),
            ),
            (
                "recovery",
                b,
                ["read_routed_b"],
                "tmp/testout/4_route.odb",
                doc["files"]["tmp/testout/4_route.odb"],
                actual_files["tmp/testout/4_route.odb"],
            ),
        ]:
            top, num = re.search(
                r"TCL_ODB_OK (\S+) (\d+)", (folder / (stages[0] + ".log")).read_text()
            ).groups()
            for s in stages:
                entries[env, kind, s, run] = dict(
                    path=path,
                    actual_path=path,
                    sha256=anchor,
                    read_sha256=actual,
                    top=top,
                    instances=int(num),
                )
    return entries


def main(d):
    public = compare.PUBLIC
    data = {
        env: compare.validate(compare.read(public / (env + ".jsonl")), env)
        for env in ("tcg", "native")
    }
    receipts = json.loads((public / "audit.json").read_text())["receipts"]
    runs = [1, 2, 3]
    archived = json.loads(
        (Path(__file__).parent / "measurements/calibration-versions.json").read_text()
    )
    versions = {(r["environment"], r["kind"], r["stage"], r["run"]): r["version"] for r in archived}
    if len(versions) != len(archived) or len(versions) != 60:
        raise ValueError("calibration metadata coverage")
    if d is not None:
        local = {key: record for run in runs for key, record in reference(d, run).items()}
        if versions != local:
            raise ValueError("archived calibration metadata differs from local evidence")
    if d is not None:
        for env, k, stage, i in versions:
            base = (
                d / "native2/series"
                if env == "native"
                else d / ("micro/trial2/raw/run" if k == "flow" else "recovery/trial1/raw/run")
            )
            actual = next(
                x
                for x in map(
                    json.loads, (base / f"{k}{i}" / "events.jsonl").read_text().splitlines()
                )
                if x["stage"] == stage
            )
            assert actual["observations"] == data[env][k, stage, i]["observations"]
    verify_series(data, receipts, versions, runs)
    print("PASS", "raw + public" if d else "public", "version-bound observations and receipts")
    for case in (
        "duplicate",
        "relabel",
        "missing",
        "rtl",
        "sta",
        "gds",
        "read_b",
        "continue_b",
        "reload_b",
        "wrong_library",
        "nonfinite",
        "malformed",
    ):
        rows, r, v = copy.deepcopy((data, receipts, versions))
        if case == "duplicate":
            r[1] = r[0]
        elif case == "relabel":
            r[1]["profile"] = r[0]["profile"]
        elif case == "missing":
            r.pop()
        elif case == "wrong_library":
            source = v["native", "recovery", "read_routed_b", 1]
            dest = v["native", "recovery", "read_b", 1]
            dest["actual_path"] = source["actual_path"]
            dest["read_sha256"] = source["read_sha256"]
        elif case in ("nonfinite", "malformed"):
            rows["native"]["flow", "sta", 1]["observations"] = [
                "worst slack max NaN" if case == "nonfinite" else "worst slack max +1ms",
                "worst slack min 2",
            ]
        else:
            rows["native"]["flow" if case in ("rtl", "sta", "gds") else "recovery", case, 1][
                "observations"
            ] = []
        try:
            verify_series(rows, r, v, runs)
        except ValueError:
            print("REJECT", case)
        else:
            raise AssertionError(case)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("python3 -B phase13b/check_series.py [PRIVATE_CALIBRATION_DIR]")
    main(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
