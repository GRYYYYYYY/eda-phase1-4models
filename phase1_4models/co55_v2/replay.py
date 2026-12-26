"""Replay only sizes and usage. No prompts, credentials, inference or invented bills."""
import json
from pathlib import Path

from .budget import Account, MAX_OUT, choices, hold_a, quote
from .review_budget import charges, verify

ROOT = Path(__file__).resolve().parent.parent
PREVIOUS = ROOT / "evidence/p12/gcd-redo"


def read(f):
    return json.loads(f.read_bytes())


def simulate():
    summary = {}
    a_hold = 0
    first = read(PREVIOUS / "A/member-start.json")["micro"]
    for k in "AB":
        vm = PREVIOUS / k
        account = Account(a_hold)
        start = read(vm / "member-start.json")["micro"]
        ledger = PREVIOUS / "attempts" / read(vm / "binding.json")["attempt"]
        measured = read(vm / "budget.json")
        n = read(vm / "review.json")["gateway_posts"]
        for seq in range(1, n + 1):
            row = read(ledger / f"response-{seq}.json")
            delta = row["delta_micro"]
            account.snapshot(delta, start - first + delta)
            reason, record = account.offer(row["input_bytes"], row["max_output"])
            assert reason is None
            record.update(input_bytes=row["input_bytes"], max_output=row["max_output"],
                          requested_output=row["max_output"], body_sha256=row["body_sha256"],
                          client_sha256=row["body_sha256"])
            verify(record, account.slot_used, account.used, a_hold)
            account.pending = quote(row["input_bytes"], row["max_output"])
            record.update(account.settle(row["usage"], row["input_bytes"], row["max_output"]))
            charges(dict(record, usage=row["usage"]))
        account.snapshot(measured["delta_micro"], start - first + measured["delta_micro"])
        assert account.used == measured["usage_guard_micro"]
        summary[k] = dict(settled=n, slot_micro=account.slot_used, padded_micro=account.used)
        if k == "A":
            assert row["stop_reason"] == "max_tokens" and row["usage"]["output_tokens"] == 8192
            end = dict(account.close(), final_meter_observed=measured["final_meter_observed"])
            a_hold = hold_a(end)
            summary[k].update(hold_micro=a_hold, terminal="output_limited")
        else:
            denied = read(ledger / f"response-{n+1}.json")
            assert denied["closed_reason"] == "slot_budget" and "sent_at" not in denied
            # No raw request retained. Allow one extra byte for a five-digit output cap.
            size = denied["input_bytes"] + 1
            trials = []
            for limit in choices(MAX_OUT):
                reason, proposal = account.offer(size, limit)
                trials.append([limit, reason])
                if reason is None:
                    break
            assert reason is None
            summary[k].update(
                historical_rejection=n+1, measured_bytes=denied["input_bytes"],
                assumed_bytes=size, assumed_member_delta_micro=account.aggregate,
                output_choices=trials, chosen_output=limit,
                old_slot_reserve_micro=quote(denied["input_bytes"], 8192).pair,
                old_slot_total_micro=account.used + quote(denied["input_bytes"], 8192).pair,
                new_slot_total_micro=proposal["prior_guard_micro"]+proposal["slot_reserve_micro"],
                new_pair_total_micro=proposal["prior_pair_guard_micro"]+proposal["reserve_micro"],
                **proposal)
    return dict(provider_posts=0, historical_usage=True, counterfactual=True, **summary)


if __name__ == "__main__":
    print(json.dumps(simulate(), indent=2))
