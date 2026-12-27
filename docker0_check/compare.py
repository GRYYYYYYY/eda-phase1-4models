"""Cross-check the public GCD snapshot with Python's standard library."""
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
SNAPSHOT = ROOT / "snapshot"


def load(path):
    return json.loads(path.read_bytes())


def verify_manifest():
    for line in (ROOT / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        path = (ROOT / name).resolve()
        assert path.is_relative_to(ROOT) and path.is_file(), name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, name


def check_probe(record, fixed, files):
    assert record["uid"] == 2000 and record["owner"] == 0
    assert record["mode"] == ("0o555" if fixed else "0o644")
    assert record["searchable"] is fixed and not record["writable"]
    assert record["spec_names"] and record["workdir_write"] and record["hidden_denied"]
    assert record["official_selfcheck"] and set(record["files"]) == files
    for item in record["files"].values():
        if fixed:
            assert item == dict(read=True, sha_match=True, mode="0o644", writable=False)
        else:
            assert item == dict(read=False, reason="EACCES")
    tools = record["toolchain"]
    assert set(tools) == {"iverilog", "vvp", "yosys", "openroad", "klayout"}
    for name, status in tools.items():
        assert status["bare"] == (name != "openroad") and status["after_env"]
        if name in ("openroad", "yosys"):
            assert status["version_runs"]


def verify_hosts(cfg):
    files = {Path(p).name for p in cfg["context"] if p.startswith("spec/")}
    assert files == {"functional.md", "interface.md", "ir_supply.json"}
    hosts = [load(SNAPSHOT / f"{role}.json") for role in ("local", "docker0")]
    assert hosts[0]["base"] == hosts[1]["base"]
    assert hosts[0]["checks"] == hosts[1]["checks"]
    for role, host in zip(("local", "docker0"), hosts, strict=True):
        assert host["docker"] == "28.5.2"
        assert host["cached_steps"] == ["FROM"] and host["spec_copy_executed"]
        assert host["images"]["archived"] == cfg["image"] != host["images"]["rebuilt"]
        assert len(host["checks"]) == 4
        for image in ("archived", "rebuilt"):
            for variant in ("original", "directory_0555"):
                row = host["checks"][image + "/" + variant]
                check_probe(row, variant == "directory_0555", files)
                count = sum(f["read"] for f in row["files"].values())
                print(f"{role:8} {image:8} {variant:14} {row['mode']}  readable={count}/3")
    return hosts[0]["checks"]


def verify_harbor(cfg, checks):
    trials = load(SNAPSHOT / "harbor.json")
    assert set(trials) == {"runtime", "build"}
    for variant, trial in trials.items():
        assert trial["harbor"] == "0.21.0" and trial["docker"] == "28.5.2"
        assert trial["archived"] == cfg["image"] and not trial["image_matches_archive"]
        isolation = trial["isolation"]
        assert isolation["network_mode"] == "none" and isolation["allocated_cpus"] == 16
        assert isolation["memory_bytes"] == 24 * 2**30 and isolation["pids_limit"] == 4096
        assert isolation["actual_image_id"] != cfg["image"]
        before = "original" if variant == "runtime" else "directory_0555"
        assert trial["before"] == checks["archived/" + before]
        assert trial["after"] == checks["archived/directory_0555"]
        assert trial["rtl"] == trial["gates"] == trial["repeat"]
        assert trial["rtl"] == "PASS transactions=128 reset_aborts=2 max_latency=30"
        assert trial["instances"] == 420
        assert trial["readback"] == "READBACK top=gcd instances=420 rows=35 terminals=54"
        assert trial["sealed"] == "complete" and trial["stopped"]
        assert set(trial["sha256"]) == {"gates.v", "floorplan.odb"}
        assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in trial["sha256"].values())
        print(variant, trial["rtl"], trial["readback"])
    for key in ("actual_image_id", "context_sha256"):
        assert trials["runtime"]["isolation"][key] != trials["build"]["isolation"][key]
    assert trials["runtime"]["sha256"] == trials["build"]["sha256"]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions by running without -O")
    verify_manifest()
    inputs = load(ROOT / "inputs.json")
    verify_harbor(inputs, verify_hosts(inputs))
    print("Both hosts agree. Both Harbor runs report matching netlist and floorplan digests.")
