"""Offline tests, independent of access credentials and the live broker."""
import json
import random
import unittest

from co55_v2 import budget, review_budget


def message(size, output=32768):
    data = json.dumps({"messages": ["x"], "max_tokens": output}, separators=(",", ":")).encode()
    return data.replace(b'"x"', b'"' + b'x' * (size-len(data)+1) + b'"')


def header(data):
    return dict(body_sha256=budget.digest(data), max_output=json.loads(data)["max_tokens"])


class Budget(unittest.TestCase):
    def test_replay_boundary(self):
        a = budget.Account(5385191)
        a.used, a.slot_used = 18726593, 15652151
        a.snapshot(17632073, 28616600)
        raw = message(466797)
        row = header(raw)
        wire = a.prepare(raw, row, [])
        self.assertEqual(dict(json.loads(raw), max_tokens=16384), json.loads(wire))
        self.assertEqual(len(wire), 466797)
        self.assertEqual(row["slot_reserve_micro"], 28673768)
        self.assertEqual(row["reserve_micro"], 34406522)
        self.assertEqual(review_budget.verify(row, a.slot_used, a.used, a.previous),
                         (28673768, 34406522))
        self.assertLess(row["prior_pair_guard_micro"] + a.inflight, budget.PAIR)
        with self.assertRaisesRegex(ValueError, "unresolved"):
            a.prepare(raw, header(raw), [])

    def test_full_size_and_requested_cap(self):
        for size, limit, expected in [(600000,32768,8192), (10000,32768,32768),
                                      (10000,1000,1000), (500000,16384,16384)]:
            data = message(size, limit)
            row = header(data)
            account = budget.Account()
            wire = account.prepare(data, row, [])
            self.assertEqual(json.loads(wire)["max_tokens"], expected)
            self.assertEqual(budget.digest(wire), row["body_sha256"])
            self.assertEqual(row["input_bytes"], len(wire))
            self.assertLessEqual(account.inflight, budget.SINGLE)
            if limit == expected:
                self.assertEqual(wire, data)

    def test_high_water_and_caps(self):
        for before, pair, error in [(47_900_000,50_000_000,"slot_budget"),
                                    (2_000_000,99_900_000,"pair_budget")]:
            a = budget.Account()
            a.snapshot(before, pair)
            data = message(1200)
            row = header(data)
            with self.assertRaisesRegex(ValueError, error):
                a.prepare(data, row, [])
            self.assertEqual(a.inflight, 0)
            self.assertEqual(row["max_output"], 8192)
            review_budget.verify(row, 0, 0, 0, error)
            with self.assertRaisesRegex(ValueError, "unresolved"):
                a.prepare(data, header(data), [])
            with self.assertRaisesRegex(ValueError, "meter_reset"):
                a.snapshot(before-1, pair)

    def test_duplicate_and_invalid(self):
        a = budget.Account()
        for cap in (0, True, 32769, 1.5, -1):
            data = message(100, cap)
            with self.assertRaises(ValueError):
                a.prepare(data, header(data), [])
        data = b'{"max_tokens":10,"max_tokens":8192}'
        with self.assertRaisesRegex(ValueError, "duplicate_key"):
            a.prepare(data, header(data), [])
        data = message(600000)
        first = header(data)
        wire = a.prepare(data, first, [])
        a.settle(dict(zip(budget.KEYS, (1,2,3,4))), len(wire), first["max_output"])
        for repeat in (data, wire):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                a.prepare(repeat, header(repeat), [first])
        data = message(600001)
        with self.assertRaisesRegex(ValueError,"input_cap"):
            a.prepare(data, header(data), [])
        self.assertEqual(a.inflight, 0)

    def test_unresolved_never_released(self):
        a = budget.Account()
        raw = message(1200)
        row = header(raw)
        a.prepare(raw, row, [])
        for usage in ({}, dict(zip(budget.KEYS,(1,2,3,32769))),
                      dict(zip(budget.KEYS,(0,5297,0,1)))):
            with self.assertRaises(ValueError):
                a.settle(usage, len(raw), 32768)
            self.assertEqual(a.inflight, row["reserve_micro"])
        closed = a.close()
        with self.assertRaises(ValueError):
            budget.hold_a(dict(closed,final_meter_observed=True))
        self.assertEqual(closed["slot_inflight_micro"],row["slot_reserve_micro"])

    def test_pair_guard_under_worst_usage(self):
        rng = random.Random(20261225)
        for _ in range(800):
            size = rng.randrange(100,600001)
            previous = rng.randrange(58_000_000)
            a = budget.Account(previous)
            a.slot_used = rng.randrange(48_000_001)
            a.used = budget.padded(a.slot_used)
            a.snapshot(rng.randrange(49_000_000),rng.randrange(50_000_000,100_000_001))
            for limit in budget.TIERS:
                reason, record = a.offer(size,limit)
                if reason:
                    continue
                a.pending = budget.quote(size,limit)
                record.update(input_bytes=size, max_output=limit, requested_output=limit,
                              client_sha256="same",body_sha256="same")
                review_budget.verify(record,a.slot_used,a.used,previous)
                usage = dict(zip(budget.KEYS,(0,size+4096,0,limit)))
                record.update(a.settle(usage,size,limit), usage=usage)
                slot, pair = review_budget.charges(record)
                self.assertEqual(pair,record["reserve_micro"])
                self.assertEqual(slot,record["slot_reserve_micro"])
                self.assertLessEqual(a.slot_used, budget.SLOT)
                self.assertLessEqual(previous+a.used,budget.PAIR)
                self.assertEqual(a.inflight,0)
                break

    def test_carryover(self):
        a = budget.Account()
        a.snapshot(9000000,9000000)
        d = a.close()
        with self.assertRaises(KeyError):
            budget.hold_a(d)
        d["final_meter_observed"] = True
        self.assertEqual(budget.hold_a(d),11000000)
        with self.assertRaises(ValueError):
            budget.hold_a(dict(d,guard_micro=1))
        with self.assertRaises(ValueError):
            budget.hold_a(dict(d,final_meter_observed=False))


class Packaging(unittest.TestCase):
    def test_versioned_handler(self):
        import tempfile
        from pathlib import Path
        from co55_v2 import stage
        if not (stage.EVIDENCE / "gcd-redo/checked.json").is_file():
            self.skipTest("requires the original private baseline")
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)/"isolated"
            pins = stage.build(p)
            self.assertEqual(pins, stage.check(p))
            self.assertEqual(pins["gate_control.py"], stage.sha(p/"gate_control.py"))
            self.assertNotIn("owner-v2.json", pins)
            self.assertNotIn("consent.json", pins)
            self.assertIn('CLAUDE_CODE_MAX_OUTPUT_TOKENS="32768"', (p/"start_vm.py").read_text())
            with self.assertRaises(FileExistsError):
                stage.build(p)
            (p/"gate_control.py").write_text("# deliberately altered test copy")
            with self.assertRaisesRegex(ValueError, "staging mismatch"):
                stage.check(p)

    def test_historical_replay(self):
        from co55_v2 import replay
        if not (replay.PREVIOUS/"checked.json").is_file():
            self.skipTest("requires the original private baseline")
        r=replay.simulate()
        self.assertEqual(r["provider_posts"], 0)
        self.assertEqual(r["A"]["settled"]+r["B"]["settled"], 31)
        self.assertEqual(r["B"]["chosen_output"], 16384)
        self.assertLess(r["B"]["new_slot_total_micro"],budget.SLOT)
        self.assertGreater(r["B"]["old_slot_total_micro"],budget.SLOT)
        self.assertLess(r["B"]["new_pair_total_micro"],budget.PAIR)
