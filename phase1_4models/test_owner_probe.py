"""Synthetic owner approvals, no real credentials, requests or attempt directories."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import owner_probe
import receipts
from adapters import IDS


class DirectProbe(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.private = Path(temp.name)
        self.base = self.private / "history"
        self.base.mkdir()
        self.limits = dict(unit="CNY", meter="test", probe=1, total=2)
        self.owner = dict(
            kind="project_owner_direct",
            stage="probe",
            route="CO55",
            channel="ssy",
            approved=True,
            requested=IDS["CO55"],
            effort="high",
            concurrency=1,
            attempts=1,
            training_use="evaluation_only",
            endpoint=owner_probe.ENDPOINT,
            independent_review=False,
            pilot_authorized=False,
            allow_retry=False,
            allow_fallback=False,
            budget=self.limits.copy(),
        )
        self.file = self.private / "co55-owner-probe.json"
        self.file.write_text(json.dumps(self.owner))
        self.file.chmod(0o600)
        self.auth = dict(
            channels={
                "ssy": dict(self.limits, netns="restricted", egress_verified=True)
            },
            routes={"CO55": IDS["CO55"]},
            approved=True,
            concurrency=1,
            stages=["probe"],
            owner_probe_sha256=receipts.pin(self.file),
            restricted_bridge=dict(
                key_location="host_only",
                endpoint=owner_probe.ENDPOINT,
                target="T",
                network="N",
                meter=dict(
                    project_scope=True,
                    member_unlimited=True,
                    listed=True,
                    checked_at=time.time(),
                ),
            ),
        )
        for item in (
            patch.object(receipts, "PRIVATE", self.private),
            patch("platform_check.private_proc", return_value=True),
            patch("platform_check.platform_id", return_value="T"),
            patch("platform_check.network_id", return_value="N"),
        ):
            item.start()
            self.addCleanup(item.stop)

    def authorize(self):
        return receipts.authorize(self.base, {"route": "CO55"}, "probe", self.auth)

    def test_direct_without_independent_index(self):
        result = self.authorize()
        self.assertEqual(result["authority"], "project_owner_direct")
        self.assertTrue(result["exploratory"])
        self.assertFalse(result["independent_review"])
        self.assertFalse((self.private / "reviewed.json").exists())

    def test_scope_is_fixed(self):
        for key, value in dict(
            route="CF52",
            stage="pilot",
            concurrency=2,
            attempts=2,
            independent_review=True,
            allow_retry=True,
            allow_fallback=True,
            training_use="train",
            pilot_authorized=True,
            effort="low",
            approved=False,
            endpoint="other",
        ).items():
            with self.subTest(key=key), self.assertRaises(receipts.OutsideScope):
                owner_probe.scope({**self.owner, key: value}, self.limits)
        with self.assertRaises(receipts.OutsideScope):
            receipts.authorize(self.base, {"route": "CO55"}, "pilot", self.auth)

    def test_credential_hold_still_applies(self):
        (self.private / "credential-hold.json").write_text(json.dumps(dict(hold=True)))
        with self.assertRaises(receipts.Pending):
            self.authorize()

    def test_no_resubmission_or_ignored_pending_attempt(self):
        other = self.base / "prior"
        other.mkdir()
        with self.assertRaises(receipts.Pending):
            self.authorize()
        other.rename(self.base / "probe-CO55-synthetic")
        with self.assertRaises(receipts.OutsideScope):
            self.authorize()

    def test_grant_and_budget_integrity(self):
        with self.assertRaises(receipts.Mismatch):
            owner_probe.scope(self.owner, dict(self.limits, total=3))
        self.file.write_text("{}")
        with self.assertRaises(receipts.Mismatch):
            self.authorize()

    def test_target_and_network_must_match(self):
        for key in ("target", "network", "endpoint", "key_location"):
            with (
                self.subTest(key=key),
                patch.dict(self.auth["restricted_bridge"], {key: "changed"}),
            ):
                with self.assertRaises(receipts.Mismatch):
                    self.authorize()

    def test_quota_freshness(self):
        self.auth["restricted_bridge"]["meter"]["checked_at"] -= 1201
        with self.assertRaises(receipts.Pending):
            self.authorize()
