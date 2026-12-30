"""Recount the five public calibration tables without any EDA installation."""

import csv
import hashlib
import re
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from statistics import median

if not __debug__:
    raise RuntimeError("Run without -O to enable verification")
root = Path(__file__).resolve().parent
folder = root / "docs/eda_five"
for entry in (folder / "SHA256SUMS").read_text().splitlines():
    digest, name = entry.split("  ")
    assert hashlib.sha256((root / name).read_bytes()).hexdigest() == digest, name


def read(name):
    with (folder / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


index = read("silicon_index.csv")
assert len(index) == len({r["task"] for r in index}) == 94
assert len({r["parent"] for r in index}) == 30
assert Counter(r["stage"] for r in index) == {
    "Stage 1": 9,
    "Stage 2": 4,
    "Stage 3": 66,
    "Stage 4": 15,
}
for r in index:
    for field in ["config_sha", "run_sha", "registered"]:
        assert re.fullmatch("[0-9a-f]{64}", r[field])
    assert r["registered"] != r["run_sha"]
print("94 tasks, 30 parents, 94 raw runner digest discrepancies")

rows = read("runs.csv")
assert [r["record"] for r in rows] == [f"{i:03d}" for i in range(1, 98)]


def select(bench):
    return [r for r in rows if r["benchmark"] == bench]


silicon = [r for r in select("silicon") if r["variant"] in {"default", "second_seed"}]
assert len(silicon) == 36
assert Counter(r["status"] for r in silicon) == dict(positive=14, negative=19, infra=3)
fixed = [r for r in silicon if r["environment"] != "wheel-5.38"]
assert len(fixed) == 23
assert sum(r["variant"] == "second_seed" for r in fixed) == 4
assert sum(r["control"] == "alt_oracle" for r in fixed) == 1
for r in silicon:
    if r["status"] == "infra":
        assert r not in fixed
    else:
        assert float(r["result"]) == int(r["expected"]) == int(r["control"] != "starter")
assert Counter(r["result"] for r in select("silicon") if r["stage"] == "generic netlist") == {
    "PASS": 2,
    "FAIL": 2,
}
print("SILICONBENCH 23/23 fixed, 10 valid + 3 infra wheel, 4 local gate checks")

atlas = [r for r in select("atlas") if r["stage"] == "rubric"]
assert [r["result"] for r in atlas if r["control"] == "oracle"] == [
    f"Q=1.0 OTQ={q}" for q in ("0.5522", "0.5467", "0.5355")
]
assert [r["result"] for r in atlas if r["control"] == "noop"] == ["Q=0.0 OTQ=0.0"] * 3
print("IC-Atlas 3 historical pairs, all OTQ below 1.01")

analog = [r for r in select("analog") if r["stage"] in {"T1", "T4"}]
assert len(analog) == 28 and sum(r["status"] == "infra" for r in analog) == 1
valid = [r for r in analog if r["status"] != "infra"]
assert all(r["result"] == r["expected"] for r in valid)
assert Counter(r["result"] for r in valid) == dict(P=13, D=4, I=2, F=8)
assert len({r["task"] for r in valid if r["result"] == "P"}) == 10
flags = defaultdict(set)
for r in valid:
    if r["stage"] == "T4":
        flags[r["task"]].add(r["reason"])
assert len(flags) == 4 and all(x == {"flag=True", "flag=False"} for x in flags.values())
print("AnalogPortBench 27 valid, 1 infra, 10 distinct T1 positives, 4 paired T4 checks")
for bench, reason in [("closer", "SOURCE_UNVERIFIED"), ("flux", "EXTERNAL_PLATFORM_REQUIRED")]:
    assert [r["reason"] for r in select(bench) if r["status"] == "blocked"] == [reason]
    assert {r["status"] for r in select(bench)} == {"blocked", "local_only"}
    print(bench, reason)


def timings(group, name, pairs):
    trials = defaultdict(dict)
    for r in group:
        side = r["status"]
        trial = int(r["trial"])
        assert trial not in trials[side]
        trials[side][trial] = Decimal(r["wall_s"])
    pos, neg = trials["positive"], trials["negative"]
    assert pos.keys() == neg.keys() and len(pos) == pairs and len(group) == 2 * pairs
    ids = sorted(pos)
    warm = [median([s[i] for i in ids[1:]]) for s in (pos, neg)]
    values = [pos[ids[0]], neg[ids[0]], *warm]
    print(
        name,
        pairs,
        "pairs, first +/-, repeat median +/- (s)",
        *(v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) for v in values),
    )


for case, n in [("case_0009", 3), ("case_0045", 2), ("case_0095", 4)]:
    timings(
        [
            r
            for r in fixed
            if r["task"] == case
            and r["variant"] == "default"
            and r["control"] in {"oracle", "starter"}
        ],
        case,
        n,
    )
timings(atlas, "GCD (historical)", 3)
timings(
    [r for r in valid if r["task"] == "T1__cm_simple__spec" and r["result"] in {"P", "D"}],
    "cm_simple",
    4,
)
