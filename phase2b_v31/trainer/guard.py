"""Offline recomputation of selection from eight visit records."""
import hashlib
import json
import random
import re

CAP = {"deepseek-v4-pro", "deepseek-flash"}


def check(ok, why):
    if not ok:
        raise ValueError(why)


def canon(x):
    return json.dumps(
        x, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def sha(x):
    return hashlib.sha256(canon(x).encode()).hexdigest()


def validate_selection(e):
    key = e["key"]
    arm = key["arm"]
    if arm == "PAIR":
        check(
            len(e["visits"]) == 1 and e["selected"] == [0] and key["teacher"] in CAP,
            "pair",
        )
        return
    if arm in ("S0","W2+"):
        check(not e["selected"] and not e["visits"], "baseline")
        return
    check(arm in ("W3", "W4-K", "W4-R", "B16-K", "P+", "P0", "O-soft", "O-hard"), "arm")
    v = e["visits"]
    check(
        len(v) == len(e["scores"]) == 8 and len({b["state_sha256"] for b in v}) == 8,
        "visits",
    )
    for i, b in enumerate(v):
        check(
            i == b["id"]
            and b["stratum"] == i // 4
            and 0 <= b["U"] <= 1
            and all(b[k] in (0, 1) for k in ("F", "D", "R")),
            "strata",
        )
        z = 0.4 * b["U"] + 0.3 * b["F"] + 0.2 * b["D"] + 0.1 * b["R"]
        check(abs(z - e["scores"][i]) < 1e-9 and abs(z - b["score"]) < 1e-9, "score")
    rng = random.Random(int(sha(["draw", key["seed"], key["step"]])[:16], 16))
    draw = [rng.randrange(4), 4 + rng.randrange(4)]
    best = [max(range(j, j + 4), key=e["scores"].__getitem__) for j in (0, 4)]
    wanted = list(range(8)) if arm == "W3" else draw if arm == "W4-R" else best
    check(wanted == e["selected"], "selection rule")
    if arm in ("P+", "P0", "O-soft", "O-hard"):
        check(key.get("teacher") not in CAP, "local route")


D = {"W3", "W4-R", "W4-K", "B16-K"}
O = {"O-soft", "O-hard"}
P = {"P+", "P0"}
S = {"W2+", "S0"}
DIGESTS = {"student_action_sha256", "state_sha256"}


def digest(x):
    check(type(x) is str and re.fullmatch(r"[a-f0-9]{64}", x), "digest required")
    return x


def verify(event):
    key = event["key"]
    check(set(key) == {"batch", "lock_sha256", "arm", "teacher", "step", "seed", "policy_before"},
          "selection key")
    arm = key["arm"]
    check(re.fullmatch(r"[A-Za-z0-9_-]{1,80}", key["batch"]) and
          type(key["step"]) is int and 1 <= key["step"] <= 128 and
          key["seed"] in (17, 29, 43) and type(key["seed"]) is int, "step identity")
    digest(key["policy_before"])
    digest(key["lock_sha256"])
    check(set(event) == {"key", "visits", "scores", "selected", "draw", "critical",
                         "draw_seed", "sft_plan_sha256"}, "selection fields")
    digest(event["sft_plan_sha256"])
    check(arm in D | O | P | S and
          (key["teacher"] in CAP if arm in D else key["teacher"] is None), "route")
    seed = int(sha(["draw", key["seed"], key["step"]])[:16], 16)
    check(seed == event["draw_seed"], "draw seed")
    v = event["visits"]
    if arm in S:
        check(all(event[k] == [] for k in ("selected", "draw", "critical", "visits", "scores")),
              "SFT only")
        return
    validate_selection(event)
    for b in v:
        check(set(b) == DIGESTS | {"id", "stratum", "U", "F", "D", "D_missing", "R", "score"},
              "metadata only")
        for k in DIGESTS:
            digest(b[k])
        check(all(type(b[k]) is int for k in ("id", "stratum", "F", "D", "R")) and
              type(b["D_missing"]) is bool and not (b["D_missing"] and b["D"]), "flags")
        check(type(b["U"]) in (float, int) and b["score"] == event["scores"][b["id"]] ==
              .4*b["U"] + .3*b["F"] + .2*b["D"] + .1*b["R"], "score drift")
    r = random.Random(seed)
    draw = [r.randrange(j, j+4) for j in (0, 4)]
    best = [max(range(j, j+4), key=event["scores"].__getitem__) for j in (0, 4)]
    check(event["draw"] == draw and event["critical"] == best and
          all(type(i) is int for i in event["selected"]), "counterfactual choices")
