"""Synthetic checks for settled-only CO55 accounting, with no network access."""
import hashlib
import json
import unittest

from pair_budget import BYTES, KEYS, PAIR, SLOT
from .budget import Account, MAX_OUT
from .review_budget import verify, charges


def body(size, limit=MAX_OUT):
    obj = {"max_tokens": limit, "messages": [""]}
    data = json.dumps(obj).encode()
    obj["messages"][0] = "x" * (size - len(data))
    data = json.dumps(obj).encode()
    assert len(data) == size
    return data, {"max_output": limit, "body_sha256": hashlib.sha256(data).hexdigest()}


class Settled(unittest.TestCase):
    def test_previous_denial(self):
        account = Account(9890007)
        account.slot_used, account.used = 42314087, 46979599
        account.snapshot(42314087, 56869606)
        data, row = body(243996)
        self.assertIs(account.prepare(data, row, []), data)
        self.assertEqual(verify(row, 42314087, 46979599, 9890007), (0, 0))
        self.assertEqual(account.inflight, 1)
        self.assertEqual(account.totals(), (42314087, 56869606))

    def test_boundaries_do_not_reserve_or_shorten(self):
        for size in (2000, 243996, BYTES):
            for cap in (1024, 8192, 16384, MAX_OUT):
                account = Account()
                account.snapshot(SLOT - 1, PAIR - 1)
                raw, row = body(size, cap)
                self.assertEqual(account.prepare(raw, row, []), raw)
                self.assertEqual((row["reserve_micro"], row["slot_reserve_micro"]), (0, 0))
                self.assertEqual(row["max_output"], cap)

    def test_settle_once_no_padding(self):
        account = Account()
        raw, row = body(3000)
        account.prepare(raw, row, [])
        with self.assertRaisesRegex(ValueError, "unresolved"):
            account.prepare(raw, row, [])
        usage = dict(zip(KEYS, (100, 10, 11, 50)))
        row.update(usage=usage, **account.settle(usage, len(raw), MAX_OUT))
        self.assertEqual(account.totals(), (10376, 10376))
        self.assertEqual(charges(row), account.totals())
        with self.assertRaises(ValueError):
            account.settle(usage, len(raw), MAX_OUT)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            account.prepare(raw, row, [row])

    def test_incomplete_is_unknown(self):
        account = Account()
        raw, row = body(3000)
        account.prepare(raw, row, [])
        with self.assertRaises(ValueError):
            account.settle({}, len(raw), MAX_OUT)
        report = account.close()
        self.assertEqual(report["pending_requests"], 1)
        self.assertIsNone(report["inflight_micro"])
        with self.assertRaises(ValueError):
            account.offer(200, 1024)

    def test_observed_caps_and_invalid_limits(self):
        for slot, pair, code in [(SLOT, SLOT, "slot_budget"), (0, PAIR, "pair_budget")]:
            account = Account()
            account.snapshot(slot, pair)
            raw, row = body(100)
            with self.assertRaisesRegex(ValueError, code):
                account.prepare(raw, row, [])
            self.assertEqual(verify(row, 0, 0, 0, code), (0, 0))
            self.assertEqual(account.inflight, 0)
        account = Account()
        self.assertEqual(account.offer(BYTES + 1, 10)[0], "input_cap")
        with self.assertRaises(ValueError):
            account.offer(10, MAX_OUT+1)
        account.snapshot(11, 12)
        with self.assertRaises(ValueError):
            account.snapshot(10, 12)

    def test_last_request_overrun_is_reported(self):
        account = Account()
        account.slot_used = SLOT - 1
        account.used = PAIR - 1
        raw, row = body(1000)
        account.prepare(raw, row, [])
        usage = dict(zip(KEYS, (1, 0, 0, 1)))
        row.update(usage=usage, **account.settle(usage, len(raw), MAX_OUT))
        self.assertEqual(row["slot_overrun_micro"], 167)
        self.assertEqual(row["pair_overrun_micro"], 167)
        self.assertEqual(account.offer(100, 10)[0], "slot_budget")
        self.assertEqual(account.close()["pending_requests"], 0)

    def test_peak_meter_is_not_double_counted(self):
        account = Account()
        account.snapshot(100000, 200000)
        raw, row = body(600)
        account.prepare(raw, row, [])
        usage = dict(zip(KEYS, (1, 0, 0, 1)))
        row.update(usage=usage, **account.settle(usage, len(raw), MAX_OUT))
        self.assertEqual(charges(row), (168, 168))
        self.assertEqual(account.totals(), (100000, 200000))
