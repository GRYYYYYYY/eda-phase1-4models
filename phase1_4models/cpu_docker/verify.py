"""Verify a union of separately exported official IC-Atlas CPU calibrations."""

import argparse
import csv
import gzip
import hashlib
import re
import subprocess
import sys
from pathlib import Path

base = Path(__file__).resolve().parent
sys.path.insert(0, str(base.parent))
import core
import recount
from ic_atlas_harbor.digital import runner

designs = ("gcd", "axis-arb-mux", "dds", "i2c")


def digest(path):
    with (gzip.open if path.suffix == ".gz" else open)(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_trial(f, old):
    m = core.load(f)
    name = f.stem
    d, check = m["design"], m["check"]
    assert d in designs and check in ("noop", "oracle")
    assert name == m["trial"] and re.fullmatch(d + "-" + check + "-[a-f0-9]{12}", name)
    output = "/out/trials"
    if "target" in m:
        assert d == "gcd" and m["commit"] == core.plan.PIN
        assert re.fullmatch(r"[0-9a-f]{64}", m["target"])
        output = "/repo/phase1_4models/raw/calibration"
    assert m["argv"][1:] == [
        "-m",
        "ic_atlas_harbor.digital.runner",
        "--task",
        "tasks/spec2gds/digital/" + d,
        "--trials-dir",
        output,
        "--trial-name",
        name,
        "--check",
        check,
    ]
    row = dict(
        design=d,
        check=check,
        trial=name,
        started=m["start"],
        seconds=m["seconds"],
        exit=m["exit"],
        status="NA",
        qualified="NA",
        quality="NA",
        otq="NA",
        task_passed="NA",
        checkpoints="NA",
        reward="NA",
        raw_reward="NA",
        agent_error_exit="NA",
        cpu_seconds="NA",
        image_id="NA",
        container="NA",
        layer_bytes="NA",
        odb="NA",
        same_odb="NA",
        reason="",
        source=str(
            f.relative_to(base)
            if f.is_relative_to(base)
            else f.relative_to(f.parents[3])
        ),
    )
    trial = f.with_suffix("")
    if m["exit"] or not (trial / "result.json").is_file():
        row["reason"] = "RUNNER_ERROR" if m["exit"] else "MISSING_RESULT"
        if (trial / "result.json").is_file():
            err = core.load(trial / "result.json").get("exception_info")
            if err:
                row["reason"] = err["exception_type"]
        return row
    a = recount.official(trial, check)
    if a is None:
        row["reason"] = "UNAVAILABLE"
        return row
    b = core.judge(trial, check)
    assert a == tuple(b[k] for k in ("qualified", "quality", "otq", "task_passed"))
    assert not b["timeout"]
    iso = core.load(trial / "isolation.json")
    assert iso["cap_drop"] == ["ALL"] and sorted(iso["cap_add"]) == sorted(
        runner.CAPABILITIES
    )
    assert iso["pids_limit"] == 4096 and re.fullmatch(
        r"sha256:[0-9a-f]{64}", iso["actual_image_id"]
    )
    assert re.fullmatch(r"[0-9a-f]{64}", iso["container_id"])
    if f.with_suffix(".storage").exists():
        layer = core.load(f.with_suffix(".storage"))
        assert layer["container"] == iso["container_id"]
        row["layer_bytes"] = layer["bytes"]
        assert row["layer_bytes"] == 30720 * 2**20
    assert iso["context_sha256"] == runner.context_identity(
        core.TASK / d / "environment"
    )
    assert (trial / "task_config.toml").read_bytes() == (
        core.TASK / d / "task.toml"
    ).read_bytes()
    assert core.load(trial / "source_tests_manifest.json") == runner.test_manifest(
        core.TASK / d / "tests"
    )
    expected = core.load(trial / "source_tests_manifest.json")
    for key in ["task.toml", "measure/task.toml"]:
        expected[key] = digest(trial / "task_config.toml")
    assert core.load(trial / "official_tests_manifest.json") == expected
    runtime = core.load(trial / "runtime_config.json")
    assert runtime["storage_mb"] == 30720 and runtime["budget_n"] == (
        12 if d == "gcd" else 50
    )
    start = core.load(trial / "agent_clock_start.json")
    clock = core.load(trial / "agent_clock_end.json")["clock"]
    assert (
        all(clock[k] == v for k, v in start.items())
        and clock["state"] == "complete"
        and clock["reason"] == "finished"
    )
    spent = clock["end"]["cpu_ns"] - clock["start"]["cpu_ns"]
    assert spent >= 0 and clock["end"]["mono_ns"] >= clock["start"]["mono_ns"]
    row.update(
        cpu_seconds=spent / 1e9, image_id=b["image"], container=iso["container_id"]
    )
    row["raw_reward"] = b["reward"]
    error_exit = trial / "agent/exit-code.txt"
    if check == "oracle" and error_exit.is_file():
        row["agent_error_exit"] = int(error_exit.read_text())
        if row["agent_error_exit"] != 0:
            row["reason"] = "ORACLE_EXECUTION_FAILED"
            return row
    if row["layer_bytes"] == "NA":
        row["reason"] = "NO_STORAGE_EVIDENCE"
        return row
    for k in ("qualified", "quality", "otq", "task_passed", "reward", "checkpoints"):
        row[k] = b[k]
    oracle = check == "oracle"
    path = trial / "verifier/artifacts/graded_final"
    dbs = [p for p in [path / "6_final.odb", path / "6_final.odb.gz"] if p.is_file()]
    if dbs:
        assert len({digest(p) for p in dbs}) == 1
        row["odb"] = digest(dbs[0])
        row["same_odb"] = row["odb"] == old[d]
    if (
        bool(dbs) == oracle
        and b["qualified"] == oracle
        and abs(b["quality"] - int(oracle)) < 0.001
    ):
        row.update(status="EXPECTED")
    else:
        row.update(status="UNEXPECTED", reason="CONTROL_MISMATCH")
    return row


def main():
    p = argparse.ArgumentParser()
    p.add_argument("folders", nargs="+", type=Path)
    p.add_argument(
        "--require",
        choices=["gcd", "gcd-oracle", "rest", "all", "smoke", *designs[1:]],
        default="all",
    )
    p.add_argument("--csv", type=Path)
    args = p.parse_args()
    core.verify()
    old = {
        r["design"]: r["odb"]
        for r in core.rows(base.parents[1] / "published/supplemental_odb.csv")
    }
    seen = set()
    rows = []
    for folder in args.folders:
        subprocess.run(
            ["sha256sum", "--quiet", "-c", "RAW_SHA256SUMS"], cwd=folder, check=True
        )
        console = (folder / "console.log").read_text()
        assert re.search(r"^overlay\s+31457280\s+", console, re.M)
        assert all(
            s in console
            for s in [
                "Backing Filesystem: xfs",
                "prjquota",
                "Cgroup Version: 2",
                "1600000 100000",
                "25769803776",
                "4096",
                "Python 3.12.16",
                "0.21.0",
                "Power down",
                "sha256:f418503083dbc909be7c95feeb984dfb8ca09ec586e557649343ebe9cf314cc4",
                "openroad/orfs@sha256:05eec13a76cd648c255b369b7886cdf9b6a71e0afda8f48d4dab3b5e8b104045",
            ]
        )
        if "DOCKER_SMOKE_PASS" not in console:
            raise SystemExit("No valid Docker smoke test in " + str(folder))
        for partial in (folder.resolve() / "raw/trials").glob("*"):
            if not partial.is_dir() or partial.with_suffix(".json").exists():
                continue
            pol = core.load(partial / "execution_policy.json")
            match = re.fullmatch(r"(dds|i2c)-noop-[a-f0-9]{12}", partial.name)
            assert match and pol == dict(
                mode="reference-validation",
                reference_check="noop",
                no_model_calls=True,
                solution_injection_authorized=False,
            )
            assert "CHECK_RC=143" in console and not any(
                (partial / n).exists()
                for n in ["agent_clock_start.json", "isolation.json", "result.json"]
            )
            assert partial.name not in seen
            seen.add(partial.name)
            started = re.search(r"^" + partial.name + r" start (\S+)", console, re.M)[1]
            rows.append(
                dict(
                    design=match[1],
                    check="noop",
                    trial=partial.name,
                    started=started,
                    seconds="NA",
                    exit="NA",
                    status="NA",
                    qualified="NA",
                    quality="NA",
                    otq="NA",
                    task_passed="NA",
                    checkpoints="NA",
                    reward="NA",
                    raw_reward="NA",
                    agent_error_exit="NA",
                    cpu_seconds="NA",
                    image_id="NA",
                    container="NA",
                    layer_bytes="NA",
                    odb="NA",
                    same_odb="NA",
                    reason="INTERRUPTED_DURING_BUILD",
                    source=str(
                        partial.relative_to(base)
                        if partial.is_relative_to(base)
                        else partial.relative_to(partial.parents[3])
                    ),
                )
            )
            print(partial.name, "NA", "INTERRUPTED_DURING_BUILD")
        for f in sorted(
            (folder.resolve() / "raw/trials").glob("*.json"),
            key=lambda x: core.load(x)["start"],
        ):
            assert f.stem not in seen
            seen.add(f.stem)
            row = check_trial(f, old)
            rows.append(row)
            print(row["trial"], row["status"], row["quality"], row["reason"])
    rows.sort(key=lambda r: r["started"])
    if args.csv and rows:
        with args.csv.open("x", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rows[0])
            w.writeheader()
            w.writerows(rows)
    ok = [r for r in rows if r["status"] == "EXPECTED"]
    assert len({r["container"] for r in ok}) == len(ok)
    needed = {"all": designs, "gcd": ["gcd"], "rest": designs[1:], "smoke": []}.get(
        args.require, [args.require]
    )
    missing = {(d, c) for d in needed for c in ("noop", "oracle")} - {
        (r["design"], r["check"]) for r in ok
    }
    if args.require == "gcd-oracle":
        missing = {("gcd", "oracle")} - {(r["design"], r["check"]) for r in ok}
    print("Expected:", len(ok), "Attempts:", len(rows), "Missing:", sorted(missing))
    latest = {(r["design"], r["check"]): r["status"] for r in rows}
    if (
        missing
        or any(r["status"] == "UNEXPECTED" for r in rows)
        or any(value != "EXPECTED" for value in latest.values())
    ):
        sys.exit(1)


if __name__ == "__main__":
    main()
