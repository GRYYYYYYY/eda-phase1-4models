"""Recompute the no-reservation policy independently using integer tenths."""
import hashlib


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(row, slot_total, pair_total, previous, denied=None):
    assert row["policy"] == "settled_usage_only"
    assert row["reserve_micro"] == row["slot_reserve_micro"] == 0
    assert row["client_sha256"] == row["body_sha256"]
    assert row["client_bytes"] == row["input_bytes"] > 0
    assert 0 < row["max_output"] == row["requested_output"] <= 32768
    assert row["pair_delta_micro"] >= row["delta_micro"] >= 0
    assert (row["slot_book_before"], row["pair_book_before"]) == (slot_total, previous + pair_total)
    slot = max(slot_total, row["delta_micro"])
    pair = max(previous + max(pair_total, row["delta_micro"]), row["pair_delta_micro"])
    assert (slot, pair) == (row["prior_guard_micro"], row["prior_pair_guard_micro"])
    reason = None
    if row["input_bytes"] > 3000000:
        reason = "input_cap"
    else:
        full = min(1000000, 4096 + row["input_bytes"])
        limit = full
        if row["anchor_seq"] is not None:
            assert row["anchor_seq"] == row["seq"] - 1 and row["suffix_bytes"] >= 256
            limit = min(full,4096+row["anchor_input"]+row["suffix_bytes"]+row["history_output"])
        assert row["input_limit"] == limit
        ceiling = limit*56 + row["requested_output"]*140
        assert row["charge_ceiling_micro"] == ceiling
        assert row["single_ceiling_micro"] == limit*56 + row["requested_output"]*140
        if row["single_ceiling_micro"] > 42000000:
            reason = "request_cap"
        elif pair + ceiling > 300000000:
            reason = "pair_budget"
    assert reason == denied
    return 0, 0


def charges(row):
    u = row["usage"]
    i, w, r, o = (u[k] for k in ("input_tokens", "cache_creation_input_tokens",
                                 "cache_read_input_tokens", "output_tokens"))
    assert len(u) == 4 and all(type(x) is int and x >= 0 for x in (i, w, r, o))
    assert 0 < i + w + r <= row["input_limit"]
    assert 0 < o <= row["max_output"]
    base = (280*i + 14*r + 1400*o + 9)//10
    high = base + 56*w
    assert high == row["estimate_high_micro"] == row["slot_booked_micro"] == row["booked_micro"] <= 42000000
    assert base + 35*w == row["estimate_low_micro"]
    pair = max(row["prior_pair_guard_micro"], row["pair_book_before"] + high)
    assert high <= row["charge_ceiling_micro"] and pair <= 300000000
    assert row["pair_reached"] == (pair >= 300000000)
    return high, high
