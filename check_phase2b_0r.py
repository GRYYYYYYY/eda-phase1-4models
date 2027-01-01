"""Offline consistency checks for the published Phase 2B.0R aggregates."""
import csv
import json
from math import isclose
from pathlib import Path

DATA = Path(__file__).resolve().parent / "docs" / "phase2b_0r"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def table(name, *key):
    with (DATA / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    index = {tuple(row[k] for k in key): row for row in rows}
    require(len(index) == len(rows), name + " duplicate")
    return index


def sums(total, parts, fields):
    for field in fields.split():
        require(int(total[field]) == sum(int(row[field]) for row in parts), field)


def student():
    scores = table("format", "checkpoint", "task")
    fields = "total stopped parsed matched executed completed eligible passed unsafe tokens"
    kinds = ("edit", "hold", "rebuild")
    for ck, expected in zip(("F-0", "F-8", "F-32", "F2-40"), (3, 18, 2, 29)):
        row = scores[ck, "all"]
        sums(row, [scores[ck, kind] for kind in kinds], fields)
        require((int(row["total"]), int(row["matched"])) == (32, expected), ck)
    for (src, dst, field), r in table("same_set", "from", "to", "measure").items():
        require("F2" not in src + dst, "unpaired reserve set")
        both, plus, minus, neither = (int(r[k]) for k in ("both", "gained", "lost", "neither"))
        require(both + plus + minus + neither == 32, "pair size")
        require(both + minus == int(scores[src, "all"][field]), "baseline")
        require(both + plus == int(scores[dst, "all"][field]), "follow-up")
    pairs = table("student", "kind")
    sums(pairs["all",], [pairs[k,] for k in kinds], fields)
    require(int(pairs["all",]["total"]) == 96, "student coverage")


def teachers(s):
    marks = table("teachers", "project", "group", "role")
    paired = table("paired", "project", "group")
    failures = table("parse_failures", "teacher")
    fields = "n parsed returned attempts corrected edit_corrected unsafe latency_ms_sum"
    roles = ("pro", "flash")
    projects = [f"dev-{i}" for i in range(1, 5)]
    require(len(marks) == 42 and len(paired) == 21, "strata")
    eligible = []
    require((s["minimum_parsed"], s["minimum_edit_corrected"]) == (87, 1), "thresholds")
    for teacher in roles:
        for project in ["all"] + projects:
            row = marks[project, "all", teacher]
            sums(row, [marks[project, k, teacher] for k in ("edit", "hold", "rebuild")], fields)
        overall = marks["all", "all", teacher]
        sums(overall, [marks[p, "all", teacher] for p in projects], fields)
        require(all(int(overall[f]) == 96 for f in ("n", "returned", "attempts")), "responses")
        fail_count = sum(int(v) for k, v in failures[teacher,].items() if k != "teacher")
        require(int(overall["parsed"]) + fail_count == 96, "first failures")
        edits = int(marks["all", "edit", teacher]["corrected"])
        require(edits == int(overall["edit_corrected"]), "edit corrections")
        if int(overall["parsed"]) >= 87 and edits >= 1:
            eligible.append(teacher)
    require(eligible == s["eligible"] == [] and s["selected"] is None, "eligibility")
    for key, r in paired.items():
        both, none = int(r["both"]), int(r["neither"])
        exclusive = sum(int(r[t + "_only"]) for t in roles)
        for t in roles:
            m = marks[key + (t,)]
            require(both + int(r[t + "_only"]) == int(m["corrected"]), "paired attribution")
            require(both + none + exclusive == int(m["n"]), "pair denominator")
    require(s["agreement"] == {k: int(paired["all", "all"][k]) for k in s["agreement"]}, "agreement")


def branches(s):
    arms = table("branches", "arm")
    require(set(arms) == {(k,) for k in ("P0", "P+", "O-hard", "O-soft")}, "branches")
    updates = sum(r["updates"] for r in s["warmup"])
    sft = sum(r["sft_positions"] for r in s["warmup"])
    require((updates, sft) == (40, 40960), "warmup")
    for r in arms.values():
        require(int(r["steps"]) == 1 and int(r["withdrawn"]) == 8, "single step")
        require(int(r["withdraw_calls"]) == 0 and int(r["external_calls"]) == 0, "withdrawal")
        require(int(r["both"]) <= min(int(r["passed"]), int(r["submitted"])), "submission")
        require(int(r["sft"]) + int(r["candidate_weight"]) == 1024, "step accounting")
        sft += int(r["sft"])
    require(sft == 44928, "total SFT positions")
    effects = table("effects", "arm")
    for name in ("O-hard", "O-soft"):
        r = effects[name,]
        passed = []
        for delta, noise, limit in (("on_off_gradient", "gradient_noise", "gradient_threshold"),
                                    ("on_off_2BA", "repeat_2BA", "threshold")):
            threshold = max(1e-6, 5 * float(r[noise]))
            require(isclose(float(r[limit]), threshold), "noise threshold")
            passed.append(float(r[delta]) > threshold)
        require(passed == [name == "O-hard", False] and r["gpu_verdict"] == "UNPROVEN", name)
    precision = table("precision", "category")
    pooled = precision.pop(("all",))
    sums(pooled, list(precision.values()), "groups positions top_matches")


def main():
    report = json.loads((DATA / "summary.json").read_text(encoding="utf-8"))
    student()
    teachers(report["v32"])
    branches(report["v32"])
    designs = table("matrix", "group", "seed", "arm")
    require(len(designs) == 25, "planned arms")
    for group, seed, n in [("pilot", 17, 8), ("dose", 17, 32)] + [
        ("main", seed, 128) for seed in (17, 29, 43)
    ]:
        for arm in "ABCDE":
            row = designs[group, str(seed), arm]
            require(int(row["design_steps_if_full"]) == n, "design size")
            require(int(row["design_queries_if_full"]) == (0 if arm == "A" else 2 * n), "slots")
            require(all(int(row[f]) == 0 for f in ("executed_steps", "new_queries", "trained_SFT",
                                                     "trained_teacher_positions")), "not executed")
            require(row["status"] == "NOT_RUN" and row["effect"] == "NA", "unmeasured")
    require(report["v33"]["comparisons"] == {"D-C": None, "E-D": None}, "no blind scores")
    print("PASS  96 development pairs, no eligible teacher, 40 warmup + 4 independent updates.")
    print("v3.3 pilot, main, dose and blind evaluation were not run.")


if __name__ == "__main__":
    main()
