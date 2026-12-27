"""CO55 usage meter. No credentials, spending authorization, network or retries.

The host must verify the new scope, hold the session lock and persist its ledger.
Amounts are integer micro-CNY. Legacy *ceiling* and input_limit fields record
forecasts only. A discrepancy is attached to the settled row for notification.
"""
import hashlib
import json

from pair_budget import KEYS, nominal, require

if __package__:
    from co55_shared.meter_prefix import measure
else:  # Copied into a private runtime as budget_v2.py.
    from meter_prefix import measure


POLICY = "meter_only_v1"
SINGLE = SLOT = PAIR = None
BYTES = 3_000_000
MAX_OUT = 32_768
CONTEXT = 1_000_000


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate_key")
    return obj


class Account:
    """One synchronous broker session. The host owns cross-session deduplication."""

    def __init__(self, previous=0):
        require(type(previous) is int and previous >= 0, "prior_slot")
        self.previous = previous
        self.aggregate = self.total_delta = self.used = self.slot_used = 0
        self.pending = None
        self.stopped = False
        self._seen = set()

    @property
    def inflight(self):
        return int(self.pending is not None)

    def snapshot(self, delta, pair_delta):
        require(
            type(delta) is int and type(pair_delta) is int
            and delta >= self.aggregate and pair_delta >= self.total_delta
            and pair_delta >= delta,
            "meter_reset",
        )
        self.aggregate, self.total_delta = delta, pair_delta

    def totals(self):
        return (
            max(self.slot_used, self.aggregate),
            max(self.previous + max(self.used, self.aggregate), self.total_delta),
        )

    def offer(self, size, output, verified=None):
        require(not self.stopped and not self.inflight, "unresolved")
        require(type(size) is int and size > 0, "invalid_size")
        require(type(output) is int and 0 < output <= MAX_OUT, "output_cap")
        slot, pair = self.totals()
        row = dict(
            policy=POLICY, reserve_micro=0, slot_reserve_micro=0,
            prior_guard_micro=slot, prior_pair_guard_micro=pair,
            slot_book_before=self.slot_used, pair_book_before=self.previous + self.used,
            delta_micro=self.aggregate, pair_delta_micro=self.total_delta,
        )
        if size > BYTES:
            return "input_cap", row
        require(verified is None or type(verified) is int and verified > 0, "anchor")
        estimate = min(CONTEXT, 4096 + min(size, verified or size))
        cost = estimate * 56 + output * 140
        row.update(input_limit=estimate, charge_ceiling_micro=cost, single_ceiling_micro=cost)
        return None, row

    def prepare(self, data, row, prior):
        """Bind the native body to the ledger before the host attempts transmission."""
        require(not self.stopped and not self.inflight, "unresolved")
        require(row.get("policy", POLICY) == POLICY, "policy_mismatch")
        digest = hashlib.sha256(data).hexdigest()
        require(row["body_sha256"] == digest and type(row["max_output"]) is int, "client_body")
        require(digest not in self._seen and all(
            digest not in (r["client_sha256"], r["body_sha256"]) for r in prior
        ), "duplicate_or_damaged")
        # Refuse oversized data before allocating or parsing its JSON tree.
        size, maximum = len(data), row["max_output"]
        if size <= BYTES:
            obj = json.loads(data, object_pairs_hook=unique)
            require(type(obj.get("max_tokens")) is int and obj["max_tokens"] == maximum,
                    "client_body")
            bound = measure(obj, prior, row)
        else:
            bound = None
        reason, fields = self.offer(size, maximum, bound)
        row.update(fields, client_sha256=digest, requested_output=maximum,
                   client_bytes=size, input_bytes=size)
        if reason:
            self.stopped = True
            raise ValueError(reason)
        self._seen.add(digest)
        self.pending = (size, maximum, fields["input_limit"])
        return data

    def settle(self, usage, size, maximum):
        require(not self.stopped and self.pending is not None, "no_pending")
        try:
            require(type(size) is int and type(maximum) is int
                    and self.pending[:2] == (size, maximum), "no_pending")
            require(isinstance(usage, dict) and set(usage) == set(KEYS), "missing_usage")
            low, high = nominal(usage)
            actual = sum(usage[k] for k in KEYS[:3])
            require(actual <= CONTEXT and usage["output_tokens"] <= maximum, "usage_bounds")
        except Exception:
            # A potentially billable request remains unresolved. Never book zero.
            self.stopped = True
            raise
        exceeded = actual > self.pending[2]
        self.used += high
        self.slot_used += high
        self.pending = None
        return dict(
            estimate_low_micro=low, estimate_high_micro=high,
            booked_micro=high, slot_booked_micro=high,
            pair_reached=False, pair_overrun_micro=0,
            meter_warning="estimate_exceeded" if exceeded else None,
        )

    def close(self):
        self.stopped = True
        slot, pair = self.totals()
        remaining = None if self.pending else 0
        return dict(
            policy=POLICY, pending_requests=self.inflight,
            guard_micro=max(self.aggregate, self.used), usage_guard_micro=self.used,
            inflight_micro=remaining, slot_usage_micro=self.slot_used,
            slot_inflight_micro=remaining, delta_micro=self.aggregate,
            pair_delta_micro=self.total_delta, slot_guard_micro=slot,
            pair_guard_micro=pair, pair_overrun_micro=0,
        )
