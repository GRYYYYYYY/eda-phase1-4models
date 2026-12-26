"""No HTTP imports. Compare historical denials using sizes, counters and receipts."""
from pathlib import Path
import json

from .budget import Account
from .review_budget import charges, verify


def read(path):
    return json.loads(path.read_bytes())


def replay(base):
    checks = []
    total = posts = 0
    for label, count in (("gcd-redo", 28), ("gcd-B-explore", 10), ("gcd-B-prefix", 16)):
        d = base / label
        p = d / "attempts" / read(d / "B/binding.json")["attempt"]
        assert len(list(p.glob("post-*.json"))) == count
        billed = 0
        # Reprice known usage without generating another prompt or response.
        meter = Account()
        for seq in range(1, count + 1):
            row = read(p / f"response-{seq}.json")
            assert row["status"] == 200 and row["stream_complete"]
            size, cap = row["input_bytes"], row["max_output"]
            reason, fields = meter.offer(size, cap)
            assert reason is None
            fields.update(client_sha256=row["body_sha256"], body_sha256=row["body_sha256"],
                          client_bytes=size, input_bytes=size, requested_output=cap, max_output=cap)
            verify(fields, billed, billed, 0)
            meter.pending = (size, cap)
            charge = meter.settle(row["usage"], size, cap)
            assert row["estimate_high_micro"] == charge["booked_micro"]
            charges(dict(fields, usage=row["usage"], **charge))
            billed += charge["booked_micro"]
            posts += 1
        assert meter.used == meter.slot_used == billed
        total += billed
        denied = read(p / f"response-{count+1}.json")
        assert denied["closed_reason"] == "slot_budget" and "sent_at" not in denied
        last = read(d / "B/budget.json")
        assert last["final_meter_observed"] and last["inflight_micro"] == 0
        if label == "gcd-redo":
            slot = last["guard_micro"]
            pair = last["pair_delta_micro"]  # Historical cross-slot high-water mark.
        else:
            slot = denied["prior_guard_micro"]
            pair = denied["prior_pair_guard_micro"]
        n = denied.get("client_bytes", denied["input_bytes"])
        cap = denied.get("requested_output", denied["max_output"])
        gate = Account()
        gate.snapshot(slot, pair)
        reason, fields = gate.offer(n, cap)
        assert reason is None and fields["slot_reserve_micro"] == fields["reserve_micro"] == 0
        checks.append(dict(stage=label, rejected_ordinal=count+1, historical_posts=count,
                           input_bytes=n, requested_output=cap, historical_slot_micro=slot,
                           historical_pair_micro=pair, new_reserve_micro=0,
                           decision="pass_local_check", sent=False))
    return dict(historical_posts=posts, high_estimate_micro=total, counterfactual=checks,
                new_posts=0, historical_ledger_changed=False)


if __name__ == "__main__":
    assert __debug__
    print(json.dumps(replay(Path(__file__).resolve().parents[1]/"evidence/p12"), indent=2))
