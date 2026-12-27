"""Offline accounting and independent replay tests. No credential or transport."""
import hashlib
import json
import unittest

from . import account, review
from .account import Account


def request(text="test", maximum=32768):
    data = json.dumps(dict(model="fixture", max_tokens=maximum,
                           messages=[dict(role="user", content=text)])).encode()
    return data, dict(body_sha256=hashlib.sha256(data).hexdigest(), max_output=maximum)


def usage(normal=1, write=2, read=3, out=4):
    return dict(input_tokens=normal, cache_creation_input_tokens=write,
                cache_read_input_tokens=read, output_tokens=out)


def finish(meter, row, u):
    row.update(usage=u, **meter.settle(u, row["input_bytes"], row["max_output"]))
    return review.charges(row)


class MeterTests(unittest.TestCase):
    def test_previous_amounts_and_local_refusals_are_observations(self):
        self.assertEqual((account.SINGLE, account.SLOT, account.PAIR), (None, None, None))
        meter = Account(400_000_000)
        meter.used, meter.slot_used = 550_000_000, 500_000_000
        meter.snapshot(560_000_000, 1_000_000_000)
        self.assertEqual(meter.totals(), (560_000_000, 1_000_000_000))
        for size in (243996, 466796, 604121, 706128, 1600000, 3000000):
            why, row = meter.offer(size, 32768)
            self.assertIsNone(why)
            self.assertEqual(row["policy"], "meter_only_v1")
            self.assertEqual((row["reserve_micro"], row["slot_reserve_micro"]), (0, 0))
        self.assertGreater(row["charge_ceiling_micro"], 42_000_000)
        self.assertEqual(meter.inflight, 0)
        self.assertEqual(meter.close()["pair_guard_micro"], 1_000_000_000)

    def test_no_sender_or_post_receipt_amount_cap(self):
        meter = Account(9_890_007)
        meter.used = 295_000_000
        meter.slot_used = 290_000_000
        data, row = request("x" * 1_600_000)
        self.assertIs(meter.prepare(data, row, []), data)
        self.assertEqual(review.verify(row, 290_000_000, 295_000_000, 9_890_007), (0, 0))
        self.assertEqual(finish(meter, row, usage(0, 900000, 0, 32768)), (54_987_520,) * 2)
        self.assertIsNone(row["meter_warning"])
        self.assertEqual(meter.totals(), (344_987_520, 359_877_527))
        self.assertIsNone(meter.offer(3_000_000, 32768)[0])

    def test_underestimate_is_booked_and_next_request_can_proceed(self):
        meter = Account()
        data, row = request("small")
        meter.prepare(data, row, [])
        finish(meter, row, usage(0, 850000, 0, 10))
        self.assertGreater(row["booked_micro"], row["charge_ceiling_micro"])
        self.assertEqual(row["meter_warning"], "estimate_exceeded")
        self.assertEqual((meter.used, meter.inflight), (47_601_400, 0))
        other, next_row = request("next")
        self.assertIs(meter.prepare(other, next_row, [row]), other)
        review.verify(next_row, 47_601_400, 47_601_400, 0)
        finish(meter, next_row, usage())
        self.assertEqual(meter.close()["pending_requests"], 0)

    def test_anchored_history_remains_telemetry(self):
        meter = Account()
        data, first = request("x" * 400_000)
        meter.prepare(data, first, [])
        finish(meter, first, usage(1, 30000, 90, 100))
        first.update(seq=1, status=200, observed="fixture", stream_complete=True,
                     tools=["id"], stop_reason="tool_use")
        obj = json.loads(data)
        obj["messages"].extend([dict(role="assistant", content="ok"), dict(role="user", content="ok")])
        second = json.dumps(obj).encode()
        row = dict(seq=2, body_sha256=hashlib.sha256(second).hexdigest(),
                   max_output=32768, returned=["id"], prior_tool_result=True)
        meter.prepare(second, row, [first])
        self.assertEqual(row["anchor_seq"], 1)
        self.assertLess(row["input_limit"], 40000)
        review.verify(row, meter.slot_used, meter.used, 0)
        finish(meter, row, usage(1, 0, 40500, 2))
        self.assertEqual(row["meter_warning"], "estimate_exceeded")
        with self.assertRaises(AssertionError):
            review.charges(dict(row, meter_warning=None))

    def test_unsettled_request_is_uncertain_and_blocks_another(self):
        meter = Account()
        data, row = request()
        meter.prepare(data, row, [])
        self.assertEqual(meter.inflight, 1)
        with self.assertRaisesRegex(ValueError, "unresolved"):
            meter.prepare(*request("other"), [])
        state = meter.close()
        self.assertEqual(state["pending_requests"], 1)
        self.assertIsNone(state["inflight_micro"])
        self.assertIsNone(state["slot_inflight_micro"])
        with self.assertRaises(ValueError):
            meter.offer(42, 1)

    def test_repeated_request_or_receipt_does_not_double_book(self):
        meter = Account()
        data, row = request()
        meter.prepare(data, row, [])
        finish(meter, row, usage())
        for prior in ([], [row]):
            with self.assertRaisesRegex(ValueError, "duplicate_or_damaged"):
                meter.prepare(*request(), prior)
        with self.assertRaisesRegex(ValueError, "duplicate_or_damaged"):
            Account().prepare(*request(), [row])
        with self.assertRaisesRegex(ValueError, "no_pending"):
            meter.settle(usage(), len(data), 32768)
        self.assertEqual(meter.used, row["booked_micro"])

    def test_strict_usage_and_binding(self):
        for bad in (None, {}, dict(usage(), extra=0), usage(normal=True), usage(write=-1),
                    usage(out=1.0), usage(out=0), usage(out=32769), usage(0, 0, 0, 2),
                    usage(500000, 1, 500000, 1)):
            with self.subTest(bad=bad):
                meter = Account()
                data, row = request()
                meter.prepare(data, row, [])
                with self.assertRaises(ValueError):
                    meter.settle(bad, len(data), 32768)
                self.assertEqual((meter.used, meter.inflight, meter.stopped), (0, 1, True))
        meter = Account()
        data, row = request()
        meter.prepare(data, row, [])
        with self.assertRaisesRegex(ValueError, "no_pending"):
            meter.settle(usage(), len(data) + 1, 32768)
        self.assertEqual(meter.close()["pending_requests"], 1)

    def test_transport_bounds_and_oversize_denial(self):
        for bad in (0, 32769, True, 1.0):
            with self.assertRaisesRegex(ValueError, "output_cap"):
                Account().offer(1024, bad)
        data, row = request("x" * 3_000_000)
        meter = Account()
        with self.assertRaisesRegex(ValueError, "input_cap"):
            meter.prepare(data, row, [])
        self.assertEqual(meter.inflight, 0)
        self.assertEqual(review.verify(row, 0, 0, 0, "input_cap"), (0, 0))
        with self.assertRaises(AssertionError):
            review.verify(dict(row, sent_at=1), 0, 0, 0, "input_cap")

    def test_bad_body_or_previous_policy(self):
        data, row = request()
        for changed in (dict(row, max_output=1), dict(row, body_sha256="bad"),
                        dict(row, policy="settled_usage_only")):
            with self.assertRaises(ValueError):
                Account().prepare(data, changed, [])
        raw = b'{"max_tokens":1,"max_tokens":1,"messages":[]}'
        with self.assertRaisesRegex(ValueError, "duplicate_key"):
            Account().prepare(raw, dict(max_output=1, body_sha256=hashlib.sha256(raw).hexdigest()), [])

    def test_high_water_and_regression(self):
        meter = Account(5)
        meter.snapshot(10, 25)
        for delta, pair in ((-1, 25), (9, 25), (10, 24), (26, 25), (10, True)):
            with self.assertRaisesRegex(ValueError, "meter_reset"):
                meter.snapshot(delta, pair)
        meter.snapshot(20, 25)
        self.assertEqual(meter.totals(), (20, 25))
        meter.used, meter.slot_used = 30, 27
        self.assertEqual(meter.totals(), (27, 35))
        meter.snapshot(31, 80)
        self.assertEqual(meter.totals(), (31, 80))

    def test_independent_review_rejects_tampering(self):
        meter = Account()
        data, row = request()
        meter.prepare(data, row, [])
        review.verify(row, 0, 0, 0)
        self.assertEqual(finish(meter, row, usage()), (705, 705))
        self.assertEqual(row["estimate_low_micro"], 663)
        for changed in (dict(policy="settled_usage_only"), dict(prior_pair_guard_micro=1),
                        dict(reserve_micro=False), dict(charge_ceiling_micro=0)):
            with self.assertRaises(AssertionError):
                review.verify(dict(row, **changed), 0, 0, 0)
        with self.assertRaises(AssertionError):
            review.verify(row, 0, 0, 0, "pair_budget")
        for changed in (dict(booked_micro=704), dict(pair_reached=True), dict(usage=usage(out=True)),
                        dict(meter_warning="estimate_exceeded"), dict(input_limit=99999)):
            with self.assertRaises(AssertionError):
                review.charges(dict(row, **changed))

    def test_prior_shared_runtime_still_replays_old_policy(self):
        from co55_shared.verified import Account as Legacy
        old = Legacy()
        self.assertEqual(old.offer(1600000, 32768)[0], "request_cap")
        old.snapshot(0, 300_000_000)
        self.assertEqual(old.offer(1200, 4)[0], "pair_budget")
        current = Account()
        current.snapshot(0, 300_000_000)
        self.assertIsNone(current.offer(1600000, 32768)[0])


if __name__ == "__main__":
    unittest.main()
