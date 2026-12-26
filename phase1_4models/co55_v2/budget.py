"""Dual limits in integer micro-CNY. One synchronous request may be in flight."""
import hashlib
import json
from dataclasses import dataclass

from pair_budget import BYTES, KEYS, MILLION, PAIR, SINGLE, SLOT, nominal, padded, require

TIERS = (32768, 16384, 8192)
MAX_OUT = TIERS[0]
FEE = 10_000
MARGIN = 4096
A_BUFFER = 2 * MILLION


@dataclass(frozen=True)
class Quote:
    size: int
    output: int
    slot: int
    pair: int


def quote(size, output):
    require(type(size) is int and 0 < size <= BYTES, "input_cap")
    require(type(output) is int and 0 < output <= MAX_OUT, "output_cap")
    upper = (size + MARGIN) * 56 + output * 140
    return Quote(size, output, upper + FEE, padded(upper))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate_key")
    return obj


def choices(requested):
    require(type(requested) is int and 0 < requested <= MAX_OUT, "output_cap")
    return [requested] + [t for t in TIERS if t < requested]


def hold_a(budget):
    """Only use a finalized and independently reviewed A, including member high water."""
    require(budget["final_meter_observed"] is True and budget["inflight_micro"] == 0
            and budget["slot_inflight_micro"] == 0, "A_unresolved")
    for key in ("usage_guard_micro", "slot_usage_micro", "guard_micro", "delta_micro"):
        require(type(budget[key]) is int and budget[key] >= 0, "A_meter")
    guard = max(budget["usage_guard_micro"], budget["delta_micro"])
    require(budget["guard_micro"] == guard and guard <= PAIR - A_BUFFER
            and budget["slot_usage_micro"] <= budget["usage_guard_micro"]
            and budget["slot_usage_micro"] <= SLOT, "A_guard")
    return guard + A_BUFFER


class Account:
    def __init__(self, previous=0):
        require(type(previous) is int and 0 <= previous <= PAIR, "prior_slot")
        self.previous = previous
        self.aggregate = self.total_delta = 0
        self.used = self.slot_used = 0
        self.pending = None
        self.stopped = False

    @property
    def inflight(self):
        return self.pending.pair if self.pending else 0

    def snapshot(self, delta, pair_delta):
        require(type(delta) is int and type(pair_delta) is int
                and delta >= self.aggregate and pair_delta >= self.total_delta
                and pair_delta >= delta, "meter_reset")
        self.aggregate, self.total_delta = delta, pair_delta

    def offer(self, size, output):
        require(not self.stopped and not self.pending, "unresolved")
        before_slot = max(self.aggregate, self.slot_used)
        before_pair = max(self.previous + max(self.aggregate, self.used), self.total_delta)
        row = dict(prior_guard_micro=before_slot, prior_pair_guard_micro=before_pair,
                   delta_micro=self.aggregate, pair_delta_micro=self.total_delta)
        if size > BYTES:
            return "input_cap", row
        q = quote(size, output)
        row.update(slot_reserve_micro=q.slot, reserve_micro=q.pair)
        if q.pair > SINGLE:
            return "request_cap", row
        if before_slot + q.slot > SLOT:
            return "slot_budget", row
        if before_pair + q.pair > PAIR:
            return "pair_budget", row
        return None, row

    def prepare(self, data, row, prior):
        """Try smaller output caps locally, before opening any provider connection."""
        obj = json.loads(data, object_pairs_hook=unique)
        requested = obj["max_tokens"]
        require(row["body_sha256"] == digest(data) and row["max_output"] == requested,
                "client_body")
        row.update(client_sha256=digest(data), client_bytes=len(data),
                   requested_output=requested)
        for limit in choices(requested):
            if limit == requested:
                body = data
            else:
                body = json.dumps(dict(obj, max_tokens=limit), ensure_ascii=False,
                                  separators=(",", ":"), allow_nan=False).encode()
            reason, fields = self.offer(len(body), limit)
            row.update(fields, input_bytes=len(body), max_output=limit, body_sha256=digest(body))
            if reason is None:
                for old in prior:
                    require({old["client_sha256"], old["body_sha256"]}.isdisjoint(
                        {row["body_sha256"], row["client_sha256"]}), "duplicate_or_damaged")
                self.pending = quote(len(body), limit)
                return body
            if reason == "input_cap":
                break
        self.stopped = True
        raise ValueError(reason)

    def settle(self, usage, size, maximum):
        require(self.pending is not None and self.pending == quote(size, maximum), "no_reserve")
        require(set(usage) == set(KEYS), "missing_usage")
        low, high = nominal(usage)
        require(sum(usage[k] for k in KEYS[:3]) <= size + MARGIN
                and usage["output_tokens"] <= maximum, "usage_bounds")
        slot, pair = high + FEE, padded(high)
        require(slot <= self.pending.slot and pair <= self.pending.pair, "reserve_exceeded")
        self.used += pair
        self.slot_used += slot
        self.pending = None
        return dict(estimate_low_micro=low, estimate_high_micro=high,
                    booked_micro=pair, slot_booked_micro=slot)

    def close(self):
        self.stopped = True
        return dict(guard_micro=max(self.aggregate, self.used) + self.inflight,
                    usage_guard_micro=self.used, inflight_micro=self.inflight,
                    slot_usage_micro=self.slot_used,
                    slot_inflight_micro=self.pending.slot if self.pending else 0,
                    delta_micro=self.aggregate, pair_delta_micro=self.total_delta)
