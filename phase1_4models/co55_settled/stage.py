"""Build a new B-only runner from the verified workpoint. Does not grant or send."""
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

pkg = Path(__file__).resolve().parent
sources = """archive_boot audit checks checkstage diag dry_review fixture_v2 forward
fresh gate_control guest independent monitor pair_broker progress restore review
start_vm test_offline wire work_control""".split()


def read(path):
    return json.loads(path.read_bytes())


def pin(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage(target):
    assert __debug__ and not os.getenv("SSY_AUTH_FILE")
    parent = target.parent / "gcd-B-prefix"
    source = target.parent / "gcd-B-prefix-check"
    for folder in (parent, source):
        subprocess.run(["sha256sum", "--quiet", "-c", "FINAL_SHA256SUMS"], cwd=folder, check=True)
    report = read(parent/"B/review.json")
    budget = read(parent/"B/budget.json")
    assert report["gateway_posts"] == 16 and report["tool_events"] == 25
    assert report["agent_seconds"] == 3447.388 and report["sealed"]
    assert read(parent/"independent.json")["verified"]
    assert budget["inflight_micro"] == budget["slot_inflight_micro"] == 0
    assert budget["final_meter_observed"]
    assert max(budget["slot_usage_micro"], budget["delta_micro"]) == 42314087
    assert budget["guard_micro"] == 46979599
    assert max(9890007 + budget["guard_micro"], budget["pair_delta_micro"]) == 56869606
    meta = read(source/"B.json")
    proof = read(source/"check/raw/verified.json")
    assert proof["files"] == 11 and proof["simulation"] and proof["posts"] == 0
    assert proof["workpoint"] == meta["point_sha256"] == pin(source/"B.point")
    assert meta["boundary"] == read(parent/"B/boundary-25.json")
    assert not meta["boundary"]["in_flight"] and meta["progress"]["completed_tools"] == 25
    assert not meta["allow_post"]
    target.mkdir(mode=0o700)
    (target/"attempts").mkdir(mode=0o700)
    for name in [s+".py" for s in sources] + ["guest-original.sh", "rates.json", "calibration.json", "docker-delta.json"]:
        shutil.copyfile(parent/name, target/name)
    shutil.copytree(parent/"overlay", target/"overlay")
    shutil.copyfile(source/"B.point", target/"overlay/source.point")
    shutil.copyfile(source/"B.json", target/"overlay/source.json")
    shutil.copyfile(pkg/"budget.py", target/"budget_v2.py")
    shutil.copyfile(pkg/"review_budget.py", target/"review_budget.py")
    scope = read(parent/"scope.json")
    assert scope["previous_agent_seconds"] == 2480.709
    scope.update(experiment="gcd-B-settled", policy="settled_usage_only",
                 previous_slot_micro=42314087, previous_pair_micro=56869606,
                 previous_padded_micro=46979599, previous_agent_seconds=5928.097,
                 remaining_seconds=51671, workpoint=meta["point_sha256"],
                 parent_manifest=pin(parent/"FINAL_SHA256SUMS"),
                 source_manifest=pin(source/"FINAL_SHA256SUMS"),
                 previous_posts=54, previous_tools=64,
                 output_tiers=[], max_output=32768, reserve_micro=0,
                 notice=scope["notice"].replace("and model/cyc.py", "out/flow1.log and model/cyc.py"))
    (target/"scope.json").write_text(json.dumps(scope, indent=2))
    (target/"consent.json").write_text(json.dumps(dict(
        decision="当前实验存在一个反复消耗费用的循环，为避免进一步加大耗费，取消预留费用限制",
        authority="project_owner_direct", independent_review=False, additional_cny=0,
        policy="settled_usage_only", authorizes_new_attempt=False), ensure_ascii=False, indent=2))
    subprocess.run(["patch", "--batch", "--fuzz=0", "-p1", "-i", str(pkg/"runtime.patch")],
                   cwd=target, check=True)
    for path in target.rglob("*.py"):
        compile(path.read_bytes(), str(path), "exec")
    print("Staged B checkpoint 25, no credentials or paid grant")


if __name__ == "__main__":
    os.umask(0o077)
    stage(pkg.parent / "evidence/p12/gcd-B-settled")
