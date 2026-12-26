"""Independent replay of permission to send. No calls to the runtime budget code."""
import hashlib
import json


def verify(row, slot_total, padded_total, previous, denied=None):
    size, output = row["input_bytes"], row["max_output"]
    requested = row["requested_output"]
    assert type(requested) is int and 0 < requested <= 32768
    assert type(output) is int and (output == requested or
                                    output in (8192, 16384) and output < requested)
    assert (row["client_sha256"] == row["body_sha256"]) == (requested == output)
    slot = max(slot_total, row["delta_micro"])
    total = max(previous + max(padded_total, row["delta_micro"]), row["pair_delta_micro"])
    assert row["pair_delta_micro"] >= row["delta_micro"] >= 0
    assert (slot, total) == (row["prior_guard_micro"], row["prior_pair_guard_micro"])
    if denied == "input_cap":
        assert size > 600000
        return 0, 0
    assert type(size) is int and 0 < size <= 600000
    upper = (4096 + size) * 56 + 140 * output
    base = upper + 10000
    padded = (upper * 12 + 9) // 10 + 10000
    assert (base, padded) == (row["slot_reserve_micro"], row["reserve_micro"])
    reason = None
    if padded > 42000000:
        reason = "request_cap"
    elif slot + base > 48000000:
        reason = "slot_budget"
    elif total + padded > 100000000:
        reason = "pair_budget"
    assert reason == denied
    if denied:
        assert output <= 8192
    return base, padded


def charges(row):
    u = row["usage"]
    i, w, r, o = (u[k] for k in ("input_tokens", "cache_creation_input_tokens",
                                 "cache_read_input_tokens", "output_tokens"))
    assert all(type(x) is int and x >= 0 for x in (i, w, r, o))
    assert 0 < i + w + r <= row["input_bytes"] + 4096
    assert 0 < o <= row["max_output"]
    base = (280 * i + 14 * r + 1400 * o + 9) // 10
    high = base + 56 * w
    assert (base + 35 * w, high) == (row["estimate_low_micro"], row["estimate_high_micro"])
    slot = high + 10000
    pair = (high * 12 + 9) // 10 + 10000
    assert slot == row["slot_booked_micro"] <= row["slot_reserve_micro"]
    assert pair == row["booked_micro"] <= row["reserve_micro"]
    return slot, pair


def read(p):
    return json.loads(p.read_bytes())


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def exposure(here, ledger):
    """Disallow B on missing, pending, stale or inconsistent evidence from A."""
    assert __debug__
    vm = here / "A"
    meter = read(vm / "budget.json")
    review = read(vm / "review.json")
    assert review["sealed"] and review["recomputed"] and review["reviewed"]
    assert review["estimate_complete"] and review["paid_retry"] == 0
    assert read(vm / "binding.json")["attempt"] == ledger.name
    assert review["manifest"] == sha(vm / "raw/manifest.json")
    assert meter["final_meter_observed"] is True
    assert meter["inflight_micro"] == meter["slot_inflight_micro"] == 0
    n = review["gateway_posts"]
    assert n == len(list(ledger.glob("post-*.json"))) == review["success_responses"]
    slot = padded = delta = 0
    for i in range(1, n + 1):
        req = read(ledger / f"post-{i}.json")
        row = read(ledger / f"response-{i}.json")
        assert req["seq"] == i and all(row[k] == v for k, v in req.items())
        assert row["status"] == 200 and row["stream_complete"] and row["observed"] == review["model"]
        assert req["pair_delta_micro"] == req["delta_micro"] >= delta
        delta = req["delta_micro"]
        verify(req, slot, padded, 0)
        a, b = charges(row)
        slot += a
        padded += b
    assert meter["delta_micro"] >= delta
    assert meter["slot_usage_micro"] == slot <= 48000000
    assert meter["usage_guard_micro"] == padded
    guard = max(padded, meter["delta_micro"])
    assert guard == meter["guard_micro"] and guard + 2000000 <= 100000000
    return dict(hold_for_A_micro=guard + 2000000, posts=n,
                budget_sha256=sha(vm / "budget.json"), review_sha256=sha(vm / "review.json"))
