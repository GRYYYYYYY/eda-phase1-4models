"""Independent recomputation of meter_only_v1 rows. No runtime meter imports."""
import hashlib
import re


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _check(ok, code):
    # Keep verification active even under python -O.
    if not ok:
        raise AssertionError(code)


def _nonnegative(*values):
    _check(all(type(x) is int and x >= 0 for x in values), "invalid_integer")


def _forecast(row):
    size, maximum = row["input_bytes"], row["requested_output"]
    estimate = min(1_000_000, size + 4096)
    if row["anchor_seq"] is not None:
        seq, anchor = row["seq"], row["anchor_seq"]
        previous, suffix, history = row["anchor_input"], row["suffix_bytes"], row["history_output"]
        _nonnegative(seq, anchor, previous, suffix, history)
        _check(anchor == seq - 1 and anchor > 0 and previous > 0 and suffix >= 256, "anchor")
        estimate = min(estimate, previous + suffix + history + 4096)
    else:
        for key in ("anchor_input", "history_output", "suffix_bytes"):
            _nonnegative(row[key])
            _check(row[key] == 0, "unexpected_anchor")
    cost = 56 * estimate + 140 * maximum
    _nonnegative(row["input_limit"], row["charge_ceiling_micro"], row["single_ceiling_micro"])
    _check(row["input_limit"] == estimate, "input_forecast")
    _check(row["charge_ceiling_micro"] == row["single_ceiling_micro"] == cost, "cost_forecast")


def verify(row, slot_total, pair_total, previous, denied=None):
    _check(row["policy"] == "meter_only_v1", "policy")
    _nonnegative(slot_total, pair_total, previous, row["reserve_micro"], row["slot_reserve_micro"],
                 row["client_bytes"], row["input_bytes"], row["max_output"], row["requested_output"],
                 row["delta_micro"], row["pair_delta_micro"], row["prior_guard_micro"],
                 row["prior_pair_guard_micro"], row["slot_book_before"], row["pair_book_before"])
    _check(row["reserve_micro"] == row["slot_reserve_micro"] == 0, "reservation")
    _check(row["client_sha256"] == row["body_sha256"]
           and re.fullmatch("[a-f0-9]{64}", row["body_sha256"]), "body")
    _check(row["client_bytes"] == row["input_bytes"] > 0, "size")
    _check(0 < row["max_output"] == row["requested_output"] <= 32_768, "output")
    _check(row["pair_delta_micro"] >= row["delta_micro"], "delta")
    _check((row["slot_book_before"], row["pair_book_before"]) ==
           (slot_total, previous + pair_total), "carry")
    slot = max(slot_total, row["delta_micro"])
    pair = max(previous + pair_total, previous + row["delta_micro"], row["pair_delta_micro"])
    _check((slot, pair) == (row["prior_guard_micro"], row["prior_pair_guard_micro"]), "totals")
    if row["input_bytes"] > 3_000_000:
        _check(denied == "input_cap" and "sent_at" not in row, "oversize")
    else:
        _check(denied is None, "unexpected_denial")
        _forecast(row)
    return 0, 0


def charges(row):
    _check(row["policy"] == "meter_only_v1", "policy")
    _nonnegative(row["input_bytes"], row["requested_output"], row["max_output"])
    _check(0 < row["input_bytes"] <= 3_000_000 and
           0 < row["requested_output"] == row["max_output"] <= 32_768, "protocol")
    _forecast(row)
    u = row["usage"]
    keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
    _check(isinstance(u, dict) and set(u) == set(keys), "usage_fields")
    normal, write, read, out = (u[k] for k in keys)
    _nonnegative(normal, write, read, out)
    actual = normal + write + read
    _check(0 < actual <= 1_000_000 and 0 < out <= row["max_output"], "usage_bounds")
    # Recompute in tenths of a micro-CNY, rounding each request upwards once.
    base = 280 * normal + 14 * read + 1400 * out
    low, high = ((base + rate * write + 9) // 10 for rate in (350, 560))
    _nonnegative(row["estimate_low_micro"], row["estimate_high_micro"],
                 row["slot_booked_micro"], row["booked_micro"], row["pair_overrun_micro"])
    _check(high == row["estimate_high_micro"] == row["slot_booked_micro"] == row["booked_micro"]
           and low == row["estimate_low_micro"], "charge")
    _check(row["pair_reached"] is False and row["pair_overrun_micro"] == 0, "budget_flag")
    warning = "estimate_exceeded" if actual > row["input_limit"] else None
    _check(row["meter_warning"] == warning, "warning")
    return high, high
