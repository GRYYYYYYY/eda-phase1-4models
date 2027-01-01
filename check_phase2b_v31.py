"""Consistency checks for the published development aggregates. No private inputs."""
import csv
import json
import math
from pathlib import Path

DATA = Path(__file__).resolve().parent / "docs" / "phase2b_v31"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def check_pairs(rows, dev):
    groups = {"all": {"all"}, "project": {"dev-1", "dev-2"},
              "type": {"edit", "hold", "rebuild"}}
    expected = {(group, name) for group, names in groups.items() for name in names}
    values = {}
    for row in rows:
        key = row["group"], row["name"]
        require(key in expected and key not in values, f"unexpected or duplicate {key}")
        require(row["split"] == "development" and row["blind"] == "NA", str(key))
        v = values[key] = {k: int(x) for k, x in row.items()
                           if k not in {"split", "group", "name", "blind"}}
        n = v["n"]
        require(n > 0 and all(0 <= x <= n for k, x in v.items()
                               if k != "delta_pro_minus_flash"), f"{key} counts")
        require(sum(v[k] for k in ("both", "pro_only", "flash_only", "neither")) == n,
                f"{key} partition")
        for t in ("pro", "flash"):
            c = v[t + "_corrected"]
            require(c == v["both"] + v[t + "_only"], f"{key} {t} pairs")
            require(v[t + "_edit_corrected"] <= c <= v[t + "_parsed"], f"{key} {t} counts")
            if key[0] == "type":
                require(v[t + "_edit_corrected"] == (c if key[1] == "edit" else 0),
                        f"{key} {t} edits")
        require(v["delta_pro_minus_flash"] == v["pro_corrected"] - v["flash_corrected"],
                f"{key} delta")
    require(set(values) == expected, "missing aggregate")
    total = values["all", "all"]
    for group in ("project", "type"):
        for k, x in total.items():
            require(sum(values[group, name][k] for name in groups[group]) == x, f"{group} {k}")
    require(total["n"] == dev["pairs"] == 96, "development size")
    require((dev["min_parsed"], dev["min_edit_corrected"]) == (87, 1), "eligibility rule")
    for t in ("pro", "flash"):
        parsed, edits = total[t + "_parsed"], total[t + "_edit_corrected"]
        require(parsed < dev["min_parsed"] or edits < dev["min_edit_corrected"],
                f"{t} eligible despite reported exclusion")
    require(dev["selected_teacher"] is None, "teacher selection")
    require(dev["generations"] == 2 * total["n"] and
            dev["actions_per_round"] == dev["generations"] + total["n"] and
            dev["replay_rounds"] == 2 and dev["disagreements"] == 0, "replay counts")
    return total


def check_arms(rows):
    fill = {"P0", "O-soft", "O-hard"}
    main = {"W2+", "W3", "W4-R", "W4-K"}
    expected = fill | main | {"S0", "P+"}
    require({r["arm"] for r in rows} == expected and len(rows) == len(expected), "arm set")
    for r in rows:
        arm = r["arm"]
        status = ("SFT_FILL_ONLY" if arm in fill else "NOT_ADMITTED" if arm in main
                  else "SFT_WARMUP" if arm == "S0" else "ABORTED_PRIVATE_RECEIPT")
        require(r["status"] == status and r["phase"] == "2B.0" and r["seed"] == "17", arm)
        require(r["blind"] == r["tau"] == "NA", f"{arm} unexpected evaluation")
        updated = int(arm == "S0" or arm in fill)
        require(int(r["updates"]) == updated and int(r["sft"]) == 1024 * updated, arm)
        require(int(r["dev_withdrawals"]) == (8 if arm in fill else 0), f"{arm} withdrawal")
        require(all(int(r[k]) == 0 for k in ("teacher_tokens", "candidate_weight", "accepted",
                                              "teacher_effect_steps", "external_sends")),
                f"{arm} unexpected supervision")
        if updated:
            check = "SFT_STEP" if arm == "S0" else "SFT_FILL"
            require(r["independent_numerics"] == check + "_NUMERICAL_CHECK_PASS", arm)
            require(0 < float(r["preclip"]) < math.inf and int(r["peak_gpu_bytes"]) > 0, arm)
        else:
            require(r["independent_numerics"] == r["preclip"] == r["peak_gpu_bytes"] == "NA", arm)


def check(directory=DATA):
    summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    total = check_pairs(read_csv(directory / "pairs.csv"), summary["development"])
    check_arms(read_csv(directory / "arms.csv"))
    require(summary["formal_training"] is False and summary["blind_evaluation"] is False,
            "unexpected formal results")
    s = summary["student_output"]
    require(s["student"]["PARSE"] == s["eos_248046"] == sum(s["format"].values()) == total["n"]
            and s["cap_or_context"] == 0, "student format accounting")
    require(0 <= s["ends_with_fence"] <= s["starts_with_fence"] <= total["n"], "fences")
    p = summary["precision"]
    require(p["Q4"]["sites"] == p["B16"]["sites"] == 8 and p["positions"] == 64
            and p["matches"] == 52 and p["B16"]["action_flips"] == 8
            and p["B16"]["selected_overlap"] == 2, "precision probe")
    require(-1 <= p["B16"]["gradient_cosine_mean"] <= 1, "gradient cosine")
    for kind in ("Q4", "B16"):
        require(all(0 < p[kind][k] < math.inf for k in ("gpu_peak_bytes", "seconds", "local_ce_mean")),
                f"{kind} measurements")
    return total


if __name__ == "__main__":
    result = check()
    print(f"PASS  {result['n']} pairs, {result['pro_corrected']} Pro and "
          f"{result['flash_corrected']} Flash corrections, no eligible teacher")
    print("4 development SFT updates, 0 teacher targets, no formal training or blind evaluation")
