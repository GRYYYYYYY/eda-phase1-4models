"""Regression checks at slot exhaustion, independent of the private experiment files."""

import json
import unittest

from .budget import SLOT, digest, quote
from .meter_prefix import encoded, measure
from .test_prefix import setup


class TestHeadroom(unittest.TestCase):
    def test_largest_output_that_fits(self):
        for cap in (32768, 16384, 8192):
            with self.subTest(cap=cap):
                account, obj, row, last = setup()
                raw = encoded(obj)
                bound = measure(obj, [last], row.copy())
                hold = quote(len(raw), cap, bound)
                account.slot_used = SLOT - hold.slot
                outgoing = account.prepare(raw, row, [last])
                self.assertEqual(json.loads(outgoing), dict(obj, max_tokens=cap))
                self.assertEqual(row["prior_guard_micro"] + row["slot_reserve_micro"], SLOT)
                self.assertEqual(account.pending, quote(len(outgoing), cap, bound))
                self.assertEqual(account.inflight, quote(len(outgoing), cap).pair)

    def test_one_micro_over_even_at_floor(self):
        account, obj, row, last = setup()
        raw = encoded(obj)
        bound = measure(obj, [last], row.copy())
        account.slot_used = SLOT - quote(len(raw), 8192, bound).slot + 1
        with self.assertRaisesRegex(ValueError, "slot_budget"):
            account.prepare(raw, row, [last])
        self.assertEqual(row["max_output"], 8192)
        self.assertEqual(account.inflight, 0)
        self.assertTrue(account.stopped)
        with self.assertRaisesRegex(ValueError, "unresolved"):
            account.offer(1, 1)

    def test_older_output_and_utf8_metadata(self):
        account, obj, row, last = setup()
        obj["metadata"] = {"test": "中文"}
        raw = encoded(obj)
        row.update(seq=3, body_sha256=digest(raw))
        older = dict(last, usage=dict(last["usage"], output_tokens=3321))
        last["seq"] = 2
        account.prepare(raw, row, [older, last])
        suffix = len(encoded(obj["messages"][-2:])) + len(encoded(obj["metadata"])) + 256
        self.assertEqual(row["input_limit"], 35870 + 3321 + suffix + 4096)

    def test_changed_tool_definition_falls_back(self):
        account, obj, row, last = setup()
        obj["tools"] = [{"name": "changed"}]
        raw = encoded(obj)
        row["body_sha256"] = digest(raw)
        with self.assertRaisesRegex(ValueError, "slot_budget"):
            account.prepare(raw, row, [last])
        self.assertIsNone(row["anchor_seq"])
        self.assertEqual(row["input_limit"], row["input_bytes"] + 4096)
