"""Small local fixtures. No network, no credentials or hidden CLI state."""

import hashlib
import unittest
from copy import deepcopy

if __package__:
    from .budget import Account, quote
    from .meter_prefix import encoded, fingerprint, measure
else:
    from budget_v2 import Account, quote
    from meter_prefix import encoded, fingerprint, measure
from pair_budget import KEYS, PAIR, SLOT


def setup():
    # Stand-in content of known length, not historical prompt material.
    base = dict(
        model="test",
        system="s",
        messages=[
            dict(
                role="user",
                content=[
                    dict(
                        type="text",
                        text="a" * 254000,
                        cache_control={"type": "ephemeral"},
                    )
                ],
            )
        ],
        max_tokens=32768,
        tools=[],
    )
    record = dict(
        seq=1,
        context_sha256=fingerprint(base, base["messages"]),
        status=200,
        stop_reason="tool_use",
        booked_micro=1200,
        stream_complete=True,
        observed="test",
        tools=["x"],
        usage=dict(zip(KEYS, [4, 1000, 34866, 13409])),
        body_sha256="old",
        client_sha256="old",
    )
    b = deepcopy(base)
    b["messages"][0]["content"] = "a" * 254000
    b["messages"] += [
        dict(role="assistant", content=[dict(type="tool_use", name="test", input={})]),
        dict(
            role="user",
            content=[dict(type="tool_result", content="z" * 45000, tool_use_id="x")],
        ),
    ]
    row = dict(
        prior_tool_result=True,
        returned=["x"],
        max_output=32768,
        seq=2,
        body_sha256=hashlib.sha256(encoded(b)).hexdigest(),
    )
    a = Account(9890007)
    a.used = 33182100
    a.slot_used = 30789512
    a.snapshot(30789512, 43072107)
    return a, b, row, record


class TestPrefix(unittest.TestCase):
    def test_positive(self):
        a, b, r, p = setup()
        raw = encoded(b)
        self.assertEqual(a.offer(len(raw), 8192)[0], "slot_budget")
        self.assertEqual(a.prepare(raw, r, [p]), raw)
        self.assertEqual(r["anchor_input"], 35870)
        self.assertEqual(r["anchor_seq"], 1)
        self.assertLess(r["slot_reserve_micro"], quote(len(raw), 32768).slot)
        self.assertEqual(r["reserve_micro"], quote(len(raw), 32768).pair)
        self.assertLessEqual(r["prior_pair_guard_micro"] + a.inflight, PAIR)
        self.assertLessEqual(r["prior_guard_micro"] + a.pending.slot, SLOT)
        self.assertRaises(ValueError, a.offer, 1, 1)
        a.settle(dict(zip(KEYS, [4, 100, 55000, 12060])), len(raw), 32768)
        self.assertEqual(a.inflight, 0)

    def test_changed_message(self):
        a, b, r, p = setup()
        b["messages"][0]["content"] = "b" * 254000
        r["body_sha256"] = hashlib.sha256(encoded(b)).hexdigest()
        self.assertRaisesRegex(ValueError, "slot_budget", a.prepare, encoded(b), r, [p])
        self.assertIsNone(r["anchor_seq"])
        self.assertEqual(a.inflight, 0)

    def test_changed_system(self):
        a, b, r, p = setup()
        b["system"] = "changed"
        self.assertIsNone(measure(b, [p], r))

    def test_missing_or_failed_receipt(self):
        a, b, r, p = setup()
        for k, v in dict(
            status=400,
            stream_complete=False,
            booked_micro=0,
            seq=2,
            tools=["other"],
            observed="other",
            stop_reason="max_tokens",
        ).items():
            self.assertIsNone(measure(b, [dict(p, **{k: v})], r))

    def test_no_anchor_first(self):
        a, b, r, p = setup()
        self.assertIsNone(measure(b, [], r))

    def test_overrun_freezes(self):
        a, b, r, p = setup()
        a.prepare(encoded(b), r, [p])
        self.assertRaisesRegex(
            ValueError,
            "usage_bounds",
            a.settle,
            dict(zip(KEYS, [r["input_limit"] + 1, 0, 0, 1])),
            len(encoded(b)),
            32768,
        )
        self.assertEqual(a.inflight, r["reserve_micro"])
        self.assertRaises(ValueError, a.offer, 1, 1)

    def test_cache_ttl(self):
        a, b, r, p = setup()
        b["messages"][0]["content"] = [
            dict(
                type="text",
                text="a" * 254000,
                cache_control=dict(type="ephemeral", ttl="1h"),
            )
        ]
        self.assertIsNone(measure(b, [p], r))

    def test_pair(self):
        a, b, r, p = setup()
        a.snapshot(30789512, 90000000)
        self.assertRaisesRegex(ValueError, "pair_budget", a.prepare, encoded(b), r, [p])
        self.assertFalse(a.inflight)

    def test_single(self):
        a, b, r, p = setup()
        self.assertEqual(a.offer(599999, 32768, 100)[0], "request_cap")

    def test_preserve_json_order(self):
        a, b, r, p = setup()
        b["tools"] = [dict(x=1, y=2)]
        t = fingerprint(b, b["messages"])
        b["tools"] = [dict(y=2, x=1)]
        self.assertNotEqual(t, fingerprint(b, b["messages"]))


if __name__ == "__main__":
    unittest.main()
