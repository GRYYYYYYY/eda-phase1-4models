"""Synthetic closeout records only. No API, VM, private baseline or credentials."""
from contextlib import redirect_stdout
import fcntl
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from co55_recovery.checkpoint import digest, encode, pack
from . import parent as p


class Parent(unittest.TestCase):
    def write(self, name, value):
        f = self.root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(value if isinstance(value, bytes) else encode(value))

    def edit(self, name, **kw):
        self.write(name, dict(p.read(self.root / name), **kw))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.write("active.lock", b"")
        self.write("scope.json", dict(official=False, route="CO55", slots=[p.RUN],
                   previous_posts=218, previous_tools=281, previous_agent_seconds=27263.145))
        self.write("B/review.json", dict(sealed=True, gate_closed="pair_budget",
                   declined=dict(forwarded=False), gateway_posts=4, tool_events=4,
                   agent_seconds=492.469))
        self.write("independent.json", dict(verified=True))
        self.write("B/budget.json", dict(pending_requests=0, inflight_micro=0,
                   slot_inflight_micro=0, final_meter_observed=True))
        attempt = p.RUN + "-abcdef123456"
        self.attempt = Path("attempts") / attempt
        ident = dict(run_id=p.RUN, route="CO55", attempt=attempt, canonical_model="claude-opus-5-5",
                     commit=p.PIN, input_sha256=p.PROMPT, effort="high")
        start = dict(ident, official=False, channel="ssy", requested=p.REQUESTED)
        self.write("B/binding.json", dict(mode="B", start=start, attempt=attempt))
        self.write(self.attempt / "start.json", start)
        self.write("calibration.json", dict(context="c"))
        ident.update(context="c", image="fixture")
        files = {"constraint.sdc": b"private-test-data", "src/gcd.v": b"design"}
        raw = pack(ident, dict(completed_tools=4, native_session=False), files)
        for i in range(1, 5):
            body = digest(str(i).encode())
            self.write(self.attempt / f"post-{i}.json", dict(body_sha256=body))
            self.write(self.attempt / f"response-{i}.json",
                       dict(seq=i, status=200, observed=p.REQUESTED, body_sha256=body,
                            stream_complete=True, booked_micro=42, estimate_high_micro=42))
            row = dict(fixture=False, attempt=attempt, latest_body=body, completed_requests=i,
                       tool=i, in_flight=0, point=digest(raw) if i == 4 else "f"*64)
            self.write(f"B/boundary-{i}.json", row)
        self.write(self.attempt / "response-5.json", dict(seq=5, closed_reason="pair_budget"))
        index = dict(identity=ident, boundary=row, point=digest(raw), allow_post=False,
                     requires_fresh_ledger_reconciliation=True,
                     members={k: digest(v) for k, v in files.items()})
        for prefix in ("extracted", "from-disk"):
            self.write(prefix + "/work.point", raw)
            self.write(prefix + "/index.json", index)

    def run_check(self, expected, code=2):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(p.main([str(self.root)]), code, output.getvalue())
        for secret in [str(self.root), "private-test-data", "abcdef123456", "src/gcd.v"]:
            self.assertNotIn(secret, output.getvalue())
        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], expected)
        self.assertIs(result["allow_post"], False)
        self.assertIs(result["official_resume"], False)
        return result

    def test_baseline_read_only(self):
        def tree():
            return {f: (f.read_bytes(), f.stat().st_mtime_ns)
                    for f in self.root.rglob("*") if f.is_file()}
        before = tree()
        result = self.run_check("MATCHES_PUBLIC_COUNTS", 0)
        self.assertEqual(result["workspace_files"], 2)
        self.assertEqual(result["cumulative_agent_seconds"], 27755.614)
        self.assertEqual(before, tree())

    def test_wrong_parent(self):
        self.edit("scope.json", previous_posts=204, previous_tools=257)
        self.edit("B/review.json", gateway_posts=14, tool_events=24)
        self.run_check("STALE_PARENT")

    def test_newer_private_progress(self):
        self.edit("scope.json", previous_posts=222, previous_tools=285)
        result = self.run_check("PRIVATE_PROGRESS_AHEAD", 3)
        self.assertEqual((result["cumulative_posts"], result["cumulative_tools"]), (226, 289))
        self.assertFalse(result["global_latest_verified"])

    def test_inconsistent_progress(self):
        self.edit("scope.json", previous_posts=224)
        self.run_check("INCONSISTENT_LINEAGE")

    def test_wrong_segment_same_total(self):
        self.edit("scope.json", previous_posts=217)
        self.edit("B/review.json", gateway_posts=5)
        self.run_check("PUBLIC_SEGMENT_MISMATCH")

    def test_lock(self):
        with (self.root / "active.lock").open("rb") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.run_check("ACTIVE_OR_LOCKED")

    def test_missing_export(self):
        (self.root / "from-disk/work.point").unlink()
        self.run_check("MISSING_EVIDENCE")

    def test_altered_export(self):
        f = self.root / "from-disk/work.point"
        f.write_bytes(b"!" + f.read_bytes()[1:])
        self.run_check("EXPORT_MISMATCH")

    def test_reject_link(self):
        f = self.root / "from-disk/work.point"
        f.unlink()
        f.symlink_to(self.root / "extracted/work.point")
        self.run_check("UNSAFE_PATH")

    def test_wrong_arm(self):
        self.edit("B/binding.json", mode="A")
        self.run_check("WRONG_BINDING")

    def test_last_post_ambiguous(self):
        self.edit(self.attempt / "response-5.json", sent_at=1)
        self.run_check("UNCERTAIN_LAST_SEND")

    def test_extra_post(self):
        self.write(self.attempt / "post-5.json", {})
        self.run_check("SEQUENCE_GAP_OR_EXTRA")

    def test_inflight(self):
        self.edit("B/budget.json", pending_requests=1, inflight_micro=None)
        self.run_check("UNRESOLVED_METER")

    def test_stream_incomplete(self):
        self.edit(self.attempt / "response-2.json", stream_complete=False)
        self.run_check("UNRESOLVED_RESPONSE")

    def test_missing_checkpoint(self):
        self.edit("B/boundary-4.json", point=None)
        self.run_check("CHECKPOINT_BEHIND_LEDGER")

    def test_earlier_boundary_changed(self):
        self.edit("B/boundary-2.json", latest_body="0"*64)
        self.run_check("BOUNDARY_MISMATCH")

    def test_independent_failed(self):
        self.edit("independent.json", verified=False)
        self.run_check("NOT_SEALED_OR_UNVERIFIED")

    def test_duplicate_field_no_leak(self):
        self.write("scope.json", b'{"secret":123,"secret":"private-test-data"}')
        self.run_check("DUPLICATE_FIELD")
