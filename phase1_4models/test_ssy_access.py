"""Synthetic records only. No network or attempt ledger."""

import io
import contextlib
from decimal import Decimal
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

from adapters import IDS
from core import ROOT
from ssy_billing import ReviewRequired, fingerprint, main, reconcile


class SSYAccess(unittest.TestCase):
    def setUp(self):
        self.session = dict(
            route="CO55",
            request_sha256=fingerprint("test-session"),
            attempt="test-attempt",
            requests=[{"request_sha256": fingerprint(n)} for n in ("x", "y")],
        )
        self.rows = [
            dict(
                request_id=n,
                model_name=IDS["CO55"],
                record_type="bill",
                is_byok=False,
                display_total_amount=v,
            )
            for n, v in (("x", 2500), ("y", 5))
        ]
        self.pages = [
            dict(
                code=0,
                data=dict(
                    page=1, total=2, total_pages=1, list_type="bill", results=self.rows
                ),
            )
        ]
        self.receipt = dict(
            request_id="test-session",
            attempt="test-attempt",
            channel="ssy",
            unit="CNY",
            requested=IDS["CO55"],
            calls=2,
            cost=0.0002505,
            subscription="NA",
        )

    def test_boot_prefix(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(sys, "argv", ["boot", "/claude"]),
            patch.object(Path, "read_text", return_value="dummy"),
            patch("os.execv") as execute,
        ):
            runpy.run_path(str(ROOT / "client_boot.py"))
            self.assertEqual(
                os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages",
                "https://router.shengsuanyun.com/api/v1/messages",
            )
            self.assertEqual(os.environ["ANTHROPIC_AUTH_TOKEN"], "dummy")
            execute.assert_called_once_with("/claude", ["/claude"])

    def test_exact_cost_and_retry(self):
        self.assertEqual(
            reconcile(self.session, self.pages, self.receipt), (2, Decimal("0.0002505"))
        )
        for r in self.rows:
            r["request_sha256"] = fingerprint(r.pop("request_id"))
        self.assertEqual(reconcile(self.session, self.pages, self.receipt)[0], 2)

    def test_multiple_pages(self):
        pages = [
            dict(
                code=0,
                data=dict(
                    page=i + 1, total=2, total_pages=2, list_type="bill", results=[r]
                ),
            )
            for i, r in enumerate(self.rows)
        ]
        self.assertEqual(reconcile(self.session, pages[::-1])[0], 2)
        for partial in ([], pages[:1], pages[:1] * 2):
            with self.assertRaises(ReviewRequired):
                reconcile(self.session, partial)

    def test_conflicts(self):
        orig = self.rows[0]
        for change in [
            dict(request_id="y"),
            dict(request_id="missing"),
            dict(request_sha256=fingerprint("another")),
            dict(is_byok=True),
            dict(is_byok=None),
            dict(record_type="other"),
            dict(model_name=IDS["CF52"]),
            dict(display_total_amount=None),
            dict(display_total_amount=True),
            dict(display_total_amount=-1),
        ]:
            self.rows[0] = dict(orig, **change)
            with (
                self.subTest(field=next(iter(change))),
                self.assertRaises(ReviewRequired),
            ):
                reconcile(self.session, self.pages)

    def test_receipt_conflicts(self):
        for change in [
            dict(calls=1),
            dict(cost=2505),
            dict(request_id="different"),
            dict(unit="USD"),
            dict(subscription=1),
            dict(attempt="other"),
            dict(requested=IDS["CF52"]),
        ]:
            with (
                self.subTest(field=next(iter(change))),
                self.assertRaises(ReviewRequired),
            ):
                reconcile(self.session, self.pages, dict(self.receipt, **change))

    def test_no_raw_logs(self):
        with tempfile.TemporaryDirectory() as d:
            files = [Path(d) / f for f in ("session", "bill", "receipt")]
            for p, item in zip(files, [self.session, self.pages[0], self.receipt]):
                p.write_text(json.dumps(item))
                p.chmod(0o600)
            output = io.StringIO()
            with (
                patch.object(
                    sys,
                    "argv",
                    ["check", str(files[0]), str(files[1]), "--receipt", str(files[2])],
                ),
                contextlib.redirect_stdout(output),
            ):
                self.assertEqual(main(), 0)
                files[1].chmod(0o644)
                self.assertEqual(main(), 1)
            for v in (
                "test-session",
                "test-attempt",
                "0.0002505",
                "2500",
                fingerprint("x"),
            ):
                self.assertNotIn(v, output.getvalue())
