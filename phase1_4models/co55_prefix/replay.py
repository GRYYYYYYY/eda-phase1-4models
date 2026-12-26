"""Counterfactual only. Do not assert historical prefix identity without raw bodies."""

import json
from pathlib import Path

from budget_v2 import Account, choices, quote
from review_budget import charges

from pair_budget import KEYS

h = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_bytes())


def simulate():
    old = h.parent / "gcd-B-explore"
    binding = read(old / "B/binding.json")
    folder = old / "attempts" / binding["attempt"]
    b = read(old / "B/budget.json")
    assert b["final_meter_observed"] and b["inflight_micro"] == 0
    denied = read(folder / "response-11.json")
    assert "sent_at" not in denied and denied["closed_reason"] == "slot_budget"
    hist = [read(folder / f"response-{i}.json") for i in range(1, 11)]
    assert all(
        r["observed"] == "anthropic/claude-opus-5.5"
        and r["status"] == 200
        and r["stream_complete"]
        for r in hist
    )
    previous = hist[-1]
    account = Account(9890007)
    account.slot_used = b["slot_usage_micro"]
    account.used = b["usage_guard_micro"]
    account.snapshot(b["slot_usage_micro"], 43072107)
    assert account.offer(denied["input_bytes"], 8192)[0] == "slot_budget"
    prev = sum(previous["usage"][key] for key in KEYS[:3])
    older = sum(r["usage"]["output_tokens"] for r in hist[:-1])
    gap = denied["input_bytes"] - previous["input_bytes"]
    check = []
    for extra in [256, 4096, 16384]:
        size = denied["input_bytes"] + 1
        cap = prev + older + gap + extra
        reason, row = account.offer(size, 32768, cap)
        assert reason is None
        check.append(
            dict(
                assumed_suffix_bytes=gap + extra,
                input_limit=row["input_limit"],
                slot_total_micro=row["prior_guard_micro"] + row["slot_reserve_micro"],
                pair_total_micro=row["prior_pair_guard_micro"] + row["reserve_micro"],
            )
        )
    count = 0
    estimate = [0, 0]
    prior_output = 0
    trials = []
    for i, x in enumerate(hist):
        size = x["input_bytes"] + 300
        bound = None
        if i:
            payer = hist[i - 1]
            bound = (
                sum(payer["usage"][k] for k in KEYS[:3])
                + prior_output
                + size
                - payer["input_bytes"]
                + 4096
            )
            prior_output += payer["usage"]["output_tokens"]
        for limit in choices(32768):
            reason, row = account.offer(size, limit, bound)
            if reason is None:
                break
        if reason or limit < x["usage"]["output_tokens"]:
            break
        trials.append([size, limit, row["slot_reserve_micro"], row["reserve_micro"]])
        account.pending = quote(size, limit, bound)
        used = account.settle(x["usage"], size, limit)
        charges(dict(used, **row, usage=x["usage"], max_output=limit, input_bytes=size))
        for idx, k in enumerate(["estimate_low_micro", "estimate_high_micro"]):
            estimate[idx] += used[k]
        count += 1
    return dict(
        assumption="unchanged prefix, estimated suffix from size difference. No archived raw requests.",
        historical_denial_micro=denied["prior_guard_micro"]
        + denied["slot_reserve_micro"],
        anchor_input=prev,
        older_output=older,
        hypothetical_11=check,
        next_run_historical_growth=dict(
            rounds_fitting=count, estimated_micro=estimate, quotes=trials
        ),
        first_request_cap=32768,
        slot_remaining_micro=48000000 - b["slot_usage_micro"],
        pair_remaining_micro=56927893,
        paid_retries=0,
        provider_posts=0,
    )


if __name__ == "__main__":
    result = simulate()
    with (h / "simulation.json").open("x") as f:
        json.dump(result, f, indent=2)
    print(
        result["hypothetical_11"],
        result["next_run_historical_growth"]["rounds_fitting"],
        result["next_run_historical_growth"]["estimated_micro"],
    )
