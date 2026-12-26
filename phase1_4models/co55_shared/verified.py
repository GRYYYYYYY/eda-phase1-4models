"""Unmodified native requests. Charge after usage, with only a combined hard ceiling."""
import hashlib
import json

if __package__:
    from .meter_prefix import measure
else:
    from meter_prefix import measure

BYTES = 3_000_000
CONTEXT = 1_000_000
from pair_budget import KEYS, SINGLE, nominal, require

PAIR = 300_000_000
MAX_OUT = 32768
POLICY = "settled_usage_only"


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate_key")
    return obj


class Account:
    def __init__(self, previous=0):
        require(type(previous) is int and 0 <= previous <= PAIR, "prior_slot")
        self.previous = previous
        self.aggregate = self.total_delta = self.used = self.slot_used = 0
        self.pending = None
        self.stopped = False

    @property
    def inflight(self):
        """Count, never a monetary amount. Used by the tool and output boundaries."""
        return int(self.pending is not None)

    def snapshot(self, delta, pair_delta):
        require(type(delta) is int and type(pair_delta) is int
                and delta >= self.aggregate and pair_delta >= self.total_delta
                and pair_delta >= delta, "meter_reset")
        self.aggregate, self.total_delta = delta, pair_delta

    def totals(self):
        return (max(self.slot_used, self.aggregate),
                max(self.previous + max(self.used, self.aggregate), self.total_delta))

    def offer(self, size, output, verified=None):
        require(not self.stopped and not self.inflight, "unresolved")
        require(type(size) is int and size > 0, "invalid_size")
        require(type(output) is int and 0 < output <= MAX_OUT, "output_cap")
        slot, pair = self.totals()
        row = dict(policy=POLICY, reserve_micro=0, slot_reserve_micro=0,
                   prior_guard_micro=slot, prior_pair_guard_micro=pair,
                   slot_book_before=self.slot_used, pair_book_before=self.previous + self.used,
                   delta_micro=self.aggregate, pair_delta_micro=self.total_delta)
        if size > BYTES:
            return "input_cap", row
        # No escrow, cache assumptions or slot cap. Bound the last uninterruptible
        # call at the maximum approved input and output tariffs before sending.
        # The single and pair checks protect the same indivisible request.
        # Cover all uncached inputs at the highest price, never assume cache
        # discounts. A failed prefix check falls back to full request bytes.
        require(verified is None or type(verified) is int and verified > 0, "anchor")
        full = min(CONTEXT, size + 4096)
        limit = min(full, verified + 4096) if verified is not None else full
        ceiling = limit * 56 + output * 140
        row.update(input_limit=limit, charge_ceiling_micro=ceiling,
                   single_ceiling_micro=limit * 56 + output * 140)
        if row["single_ceiling_micro"] > SINGLE:
            return "request_cap", row
        if ceiling > PAIR - pair:
            return "pair_budget", row
        return None, row

    def prepare(self, data, row, prior):
        obj = json.loads(data, object_pairs_hook=unique)
        requested = obj["max_tokens"]
        sha = hashlib.sha256(data).hexdigest()
        require(row["body_sha256"] == sha and row["max_output"] == requested, "client_body")
        require(all(sha not in (r["client_sha256"], r["body_sha256"]) for r in prior),
                "duplicate_or_damaged")
        bound = measure(obj, prior, row)
        reason, fields = self.offer(len(data), requested, bound)
        row.update(fields, client_sha256=sha, requested_output=requested,
                   client_bytes=len(data), input_bytes=len(data))
        if reason:
            self.stopped = True
            raise ValueError(reason)
        self.pending = (len(data), requested, fields['input_limit'])
        return data

    def settle(self, usage, size, maximum):
        require(not self.stopped and self.pending and self.pending[:2] == (size, maximum), "no_pending")
        try:
            require(set(usage) == set(KEYS), "missing_usage")
            low, high = nominal(usage)
            require(sum(usage[k] for k in KEYS[:3]) <= self.pending[2]
                    and usage["output_tokens"] <= maximum, "usage_bounds")
            require(high <= SINGLE, "request_cap")
        except Exception:
            self.stopped = True
            raise
        require(high <= PAIR - self.totals()[1], "pair_overrun")
        self.used += high
        self.slot_used += high
        self.pending = None
        slot, pair = self.totals()
        return dict(estimate_low_micro=low, estimate_high_micro=high,
                    booked_micro=high, slot_booked_micro=high,
                    pair_reached=pair >= PAIR,
                    pair_overrun_micro=max(0, pair-PAIR))

    def close(self):
        self.stopped = True
        slot, pair = self.totals()
        # Unknown liability must never look like a closed zero-cost request.
        remaining = None if self.pending else 0
        return dict(policy=POLICY, pending_requests=self.inflight,
                    guard_micro=max(self.aggregate, self.used), usage_guard_micro=self.used,
                    inflight_micro=remaining, slot_usage_micro=self.slot_used,
                    slot_inflight_micro=remaining, delta_micro=self.aggregate,
                    pair_delta_micro=self.total_delta, slot_guard_micro=slot,
                    pair_guard_micro=pair,
                    pair_overrun_micro=max(0, pair-PAIR))
