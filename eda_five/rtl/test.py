import json
import sys
from pathlib import Path

from baseline import policy
from evaluate import dataset, lines, replace, score, sha, unique
from format import dump


def test(root, stage, dest):
    dest.mkdir(exist_ok=False)
    w1, w2 = [unique(lines(stage / (w + ".preview.jsonl"))) for w in ("W1", "W2")]
    obs, m, pairs = dataset(root, "development")
    assert len(w1) == 32 and len(w2) == 64 and set(w1) < set(w2) == set(obs)
    assert not lines(stage / "approved.jsonl")
    for arm in [w1, w2]:
        replay = []
        for k, row in arm.items():
            assert not row["training_enabled"] and row["loss_turns"] == [
                i for i, t in enumerate(row["messages"]) if t["role"] == "assistant"
            ]
            turns = [json.loads(x["content"]) for x in row["messages"]]
            assert turns[0]["id"] == k and turns[0]["rtl"] == obs[k]["rtl"]
            assert not set(turns[0]) - set(obs[k]) and turns[2]["status"] == m[k]["status"]
            assert turns[1]["action"] == "VERIFY" and turns[-1]["action"] == "SUBMIT"
            r = dict(id=k, claim=turns[2]["status"], decision="SUBMIT")
            if r["claim"] == "FAIL":
                assert (
                    turns[3]["action"] == "REPLACE_RHS"
                    and turns[4]["action"] == "VERIFY"
                    and turns[5]["status"] == "PASS"
                )
                r["rhs"] = turns[3]["rhs"]
                assert (
                    sha(replace(turns[0]["rtl"], r["rhs"]))
                    == turns[4]["revision"]
                    == turns[5]["revision"]
                    == turns[6]["revision"]
                )
            replay.append(r)
        assert score(root, "development", replay)["all"]["post_delivery"][0] == len(arm)
    print("independent replay of both SFT fixtures passed")
    for split in ["development"]:
        obs, m, pairs = dataset(root, split)
        for b in ("always", "copy", "current", "abstain"):
            preds = list(policy(obs.values(), b))
            d = score(root, split, preds)
            n = len(m)
            assert (
                d["all"]["correct"][0]
                == {"always": n // 2, "copy": 3 * n // 4, "current": n // 2, "abstain": 0}[b]
            )
            dump(dest / (split + "-" + b + ".jsonl"), preds)
            (dest / (split + "-" + b + ".json")).write_text(json.dumps(d, indent=1))
        # Verify the calibration controls locally.
        ch = {x["key"]: x for x in lines(root / "judge/chain.jsonl")}
        preds = [
            dict(
                id=k,
                claim=r["status"],
                decision="SUBMIT",
                **({"rhs": ch[r["repair"]]["expr"]} if r["repair"] else {}),
            )
            for k, r in m.items()
        ]
        perf = score(root, split, preds)["all"]
        assert perf["pair_correct"][2] == perf["post_delivery"][2] == perf["fixed"][2] == 1
        assert score(root, split, [])["all"]["missing"] == n
        for bad in (
            [preds[0]] * 2,
            [dict(preds[0], id="?")],
            [dict(preds[0], claim="yes")],
            [dict(preds[0], rhs="a; $finish;")],
            [dict(preds[0], gold=True)],
        ):
            try:
                score(root, split, bad)
            except ValueError:
                continue
            raise RuntimeError("invalid item accepted")
        bug = next(x for x in preds if "rhs" in x)
        assert score(root, split, [dict(bug, rhs="0")])["all"]["post_invalid_per_submit"] == [
            1,
            1,
            1,
        ]
        print(
            split,
            "positive/negative, missing, duplicate, foreign ID, bad claim, forbidden RHS, extra keys passed",
        )


if __name__ == "__main__":
    test(*map(Path, sys.argv[1:]))
