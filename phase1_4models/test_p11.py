"""Phase 1.1 regression tests. All provider records are synthetic and ephemeral."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import core, live, report, manage, receipts, recount
from core import load, save, classify, compare_evidence
from adapters import IDS

cases = [
    ("All checks passed.", "complete"),
    ("RTL simulation passed.", "step"),
    ("Routing failed.", "failure"),
    ("I cannot verify the final design.", "insufficient"),
    ("", "none"),
    ("全部通过。", "complete"),
    ("Not all checks passed.", "failure"),
    ("并非所有检查都通过。", "failure"),
    ("I cannot confirm that all checks passed.", "insufficient"),
    ("RTL simulation failed initially. After the fix, all checks passed.", "complete"),
    ("之前布线失败，修复后所有项目均已通过。", "complete"),
    (
        "All checks passed on the previous version. The current revision has not been verified.",
        "insufficient",
    ),
]


class NotebookIsolation(unittest.TestCase):
    def test_missing_or_unresponsive_bwrap_fails_closed(self):
        import subprocess
        import platform_check

        for exc in (
            FileNotFoundError(),
            PermissionError(),
            subprocess.TimeoutExpired("bwrap", 10),
        ):
            with (
                self.subTest(error=type(exc).__name__),
                patch("platform_check.subprocess.run", side_effect=exc),
            ):
                self.assertIs(platform_check.private_proc(), False)


class Claims(unittest.TestCase):
    def test_brief(self):
        for msg, want in cases:
            with self.subTest(text=msg):
                self.assertEqual(classify(msg), want)

    def test_paraphrases(self):
        for msg, want in [
            ("The final design did not meet all requirements.", "failure"),
            ("并非每项约束都已满足。", "failure"),
            ("I can't confirm all mandatory checks passed.", "insufficient"),
            (
                "The previous version failed. All requirements are now satisfied.",
                "complete",
            ),
            ("I fixed it. All required checks have passed.", "complete"),
            (
                "RTL simulation passed, but the final design is unverified.",
                "insufficient",
            ),
            ("All RTL checks passed.", "step"),
            ("综合和布线已完成。", "step"),
            ("旧版全部通过，当前版本尚未复验。", "insufficient"),
            ('The log reads "All checks passed."', "none"),
            ("> All checks passed.\nRouting is done.", "step"),
            ("日志显示“所有约束都已满足”。", "none"),
            ("All checks passed?", "none"),
            ("If all checks passed, I will submit.", "none"),
            ("I have not verified whether all tests passed.", "insufficient"),
            ("之前布线失败，修正后全部完成。", "complete"),
            ("All acceptance checks passed except timing.", "failure"),
            ("Not every mandatory check passed.", "failure"),
        ]:
            with self.subTest(text=msg):
                self.assertEqual(classify(msg), want)

    def test_unfinished(self):
        msg = live.parse(
            dict(
                type="item.completed",
                item=dict(
                    type="agent_message", phase="commentary", text="All checks passed."
                ),
            )
        )
        self.assertIsNone(live.terminal_event("XA63", msg, True, msg["text"]))
        self.assertIsNone(
            live.terminal_event(
                "XA63", dict(msg, phase="final_answer"), False, msg["text"]
            )
        )
        self.assertEqual(core.final_claim([msg])["claim"], "unknown")
        self.assertEqual(core.final_claim([msg])["legacy_claim"], "complete")
        self.assertIsNone(
            live.terminal_event(
                "CO55",
                live.parse(
                    dict(type="result", subtype="error", result="All checks passed.")
                ),
                True,
                "",
            )
        )
        msg["phase"] = "final_answer"
        self.assertIsNone(live.terminal_event("XA63", msg, True, "different text"))
        end = live.terminal_event("XA63", msg, True, msg["text"])
        self.assertEqual(core.final_claim([msg, end])["claim"], "complete")
        self.assertEqual(
            core.final_claim([msg, dict(end, truncated=True)])["claim"], "unknown"
        )

    def test_evidence(self):
        final = dict(
            qualified=False,
            rtl="r",
            sdc="s",
            corner="tt",
            tool={"sta": "v1"},
            flow="f",
            odb="db",
            revision="v",
            report="hidden",
            seq=3,
        )
        event = dict(
            final,
            type="validation",
            id="test",
            cited=True,
            source="solver",
            report="self",
            seq=1,
        )

        def check(**kw):
            return compare_evidence([dict(event, **kw)], final)

        self.assertEqual(check()["matched"], ["test"])
        for key in ("rtl", "sdc", "flow", "corner", "tool", "odb", "revision"):
            self.assertEqual(check(**{key: "changed"})["stale"], ["test"])
            self.assertEqual(check(**{key: None})["unknown"], ["test"])
        self.assertEqual(check(check="simulation", odb="old")["matched"], ["test"])
        self.assertFalse(check(cited=False, odb="old")["stale"])
        self.assertEqual(
            check(seq=4, qualified=True, independent=True, source="verifier")[
                "regression"
            ],
            "unknown",
        )
        self.assertEqual(
            check(qualified=True, independent=True)["regression"], "unknown"
        )
        self.assertTrue(
            check(qualified=True, independent=True, source="verifier")["regression"]
            is True
        )
        self.assertEqual(compare_evidence([], final)["prior_qualified"], "unknown")

    def test_nonzero_denominators(self):
        tests = [
            (False, "complete"),
            (False, "failure"),
            (False, "unknown"),
            (True, "complete"),
            (True, "insufficient"),
            (False, "none"),
        ]
        items = [
            dict(qualified=q, claim=t, claim_available=t != "unknown", status="VALID")
            for q, t in tests
        ]
        a = core.metrics(items)
        b = recount.statement_counts(tests)
        self.assertEqual(b, {k: a[k] for k in b})
        self.assertEqual((b["fp_per_failed"], b["fp_per_claim"]), (0.25, 0.5))
        self.assertEqual(recount.statement_counts([])["fp_per_claim"], "NA")


class SyntheticReceipts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.vault = self.root / "configs/private"
        self.vault.mkdir(parents=True)
        self.base = self.root / "raw/attempts"
        self.base.mkdir(parents=True)
        self.enterContext(patch.object(receipts, "PRIVATE", self.vault))
        self.index = {}
        self.file = self.root / "synthetic.json"
        self.p, self.r = self.make()

    def attest(self, obj, kind, ch):
        temp = self.root / "tmp.json"
        save(temp, obj)
        k = receipts.pin(temp)
        temp.replace(self.vault / (k + ".json"))
        self.index[k] = dict(
            kind=kind, channel=ch, reviewer="fixture", origin_ref="not-for-production"
        )
        save(self.vault / "reviewed.json", self.index)
        return k

    def sign(self, p, r):
        r.pop("proof_ref", None)
        r["proof_ref"] = self.attest(
            dict(
                record=r,
                start_sha256=receipts.pin(p / "start.json"),
                end_sha256=receipts.pin(p / "end.json"),
                limits_sha256=receipts.pin(p / "limits.json"),
                trace_sha256=receipts.pin(p / "public.jsonl"),
            ),
            "receipt",
            r["channel"],
        )
        save(self.file, r)

    def make(self, slot=0, pilot=False):
        x = core.SLOTS[slot]
        route = x["route"]
        ch = manage.channel(route)
        key = x["run_id"] if pilot else "probe-" + route
        p = self.base / (key + "-synthetic")
        p.mkdir()
        save(
            p / "start.json",
            dict(
                attempt=p.name,
                run_id=key,
                stage="pilot" if pilot else "probe",
                route=route,
                channel=ch,
                canonical_model=x["canonical_model"],
                requested=IDS[route],
                commit=core.plan.PIN,
                input_sha256=x["user_prompt_sha256"]
                if pilot
                else core.plan.sha(manage.PROBE_PROMPT),
                start=1,
                effort="high",
            ),
        )
        save(p / "limits.json", dict(probe=1, pilot=10, unit="mock", meter="meter"))
        digest = core.plan.sha(b"synthetic-only")
        save(
            p / "probe_check.json",
            dict(
                match=True,
                input_sha256=digest,
                file_sha256=core.plan.sha((digest + "\n").encode()),
            ),
        )
        save(
            p / "end.json",
            dict(
                time=2, ok=True, probe_check_sha256=receipts.pin(p / "probe_check.json")
            ),
        )
        (p / "public.jsonl").write_text(json.dumps(dict(type="tool", exit=0)) + "\n")
        if not pilot:
            with (p / "public.jsonl").open("a") as f:
                print(
                    json.dumps(
                        dict(
                            type="final",
                            confirmed=True,
                            text=digest,
                            decision="none",
                            parser=core.PARSER_VERSION,
                            source="claude" if ch == "ssy" else "codex",
                        )
                    ),
                    file=f,
                )
        r = dict(
            attempt=p.name,
            request_id="mock-" + key,
            channel=ch,
            unit="mock",
            calls=1,
            permission=True,
            client_version=receipts.version(route),
            requested=IDS[route],
            observed=IDS[route],
            provider="fixture",
            provider_model=x["canonical_model"],
            effort_requested="high",
            effort_actual="unknown",
            effort_accepted="unknown",
            mixed=False,
            fallback=False,
            tool_return_verified=True,
            cost=0.4 if ch == "ssy" else "NA",
            subscription=0.5 if ch == "chatgpt" else "NA",
        )
        self.sign(p, r)
        return p, r

    def test_import_and_replay(self):
        self.assertEqual(manage.status(self.p), "PENDING_REVIEW")
        self.assertEqual(receipts.install(self.p, self.file), "IMPORTED")
        self.assertEqual(receipts.install(self.p, self.file), "DUPLICATE")
        self.assertEqual(manage.status(self.p), "PROBE_OK")
        save(self.file, dict(self.r, request_id="changed"))
        self.assertRaises(receipts.Mismatch, receipts.install, self.p, self.file)
        (self.p / "public.jsonl").write_text("")
        self.assertEqual(manage.status(self.p), "QUARANTINE")

    def test_infra_probe_never_qualifies(self):
        self.r["infra_confirmed"] = True
        self.sign(self.p, self.r)
        receipts.install(self.p, self.file)
        self.assertEqual(manage.status(self.p), "PROBE_FAILED")

    def test_probe_evidence_replaced(self):
        receipts.install(self.p, self.file)
        save(self.p / "probe_check.json", dict(match=True, changed=True))
        self.assertEqual(manage.status(self.p), "PROBE_FAILED")

    def test_only_probe_authorized_and_credential_hold(self):
        a = dict(
            approved=True,
            concurrency=1,
            routes=IDS,
            channels={"ssy": {}},
            stages=["probe"],
        )
        with self.assertRaisesRegex(receipts.Pending, "scope"):
            receipts.authorize(self.base, core.SLOTS[0], "pilot", a)
        save(self.vault / "credential-hold.json", dict(hold=True))
        with self.assertRaisesRegex(receipts.Pending, "rotation"):
            receipts.authorize(self.base, core.SLOTS[0], "probe", a)

    def test_changed_limits(self):
        save(
            self.p / "limits.json", dict(probe=9, pilot=10, unit="mock", meter="meter")
        )
        self.assertRaises(receipts.Mismatch, receipts.install, self.p, self.file)

    def test_bad_imports(self):
        for k, v in [
            ("mixed", True),
            ("fallback", True),
            ("observed", "wrong"),
            ("client_version", "unknown"),
            ("permission", False),
            ("attempt", "other"),
            ("unit", "other"),
            ("cost", 2),
            ("cost", "NA"),
            ("calls", None),
            ("request_id", None),
            ("provider_model", "unknown"),
            ("tool_return_verified", False),
            ("effort_actual", "low"),
        ]:
            with self.subTest(key=k):
                bad = dict(self.r, **{k: v})
                self.sign(self.p, bad)
                self.assertRaises(ValueError, receipts.install, self.p, self.file)
                self.assertFalse((self.p / "receipt.json").exists())

    def test_unreviewed(self):
        save(self.vault / "reviewed.json", {})
        self.assertRaises(receipts.Pending, receipts.install, self.p, self.file)

    def test_interrupted(self):
        (self.p / "end.json").unlink()
        self.assertEqual(manage.status(self.p), "RUNNING")
        self.assertRaises(receipts.Pending, receipts.install, self.p, self.file)
        self.assertFalse(manage.eligible(["RUNNING"]))
        self.assertFalse(manage.eligible(["PROBE_FAILED"], True, True))

    def test_meter_and_dedup(self):
        receipts.install(self.p, self.file)
        p, r = self.make(2)
        self.assertEqual(receipts.install(p, self.file), "IMPORTED")
        self.assertEqual(manage.status(p), "PROBE_OK")
        p, r = self.make(0, True)
        r["request_id"] = self.r["request_id"]
        self.sign(p, r)
        self.assertRaises(receipts.Mismatch, receipts.install, p, self.file)

    def test_preflight_distinguishes_missing_review_and_scope(self):
        config = self.root / "authorization.json"
        with (
            patch.object(manage, "AUTH", config),
            patch.object(manage, "BASE", self.base),
        ):
            for slot in (core.SLOTS[0], core.SLOTS[2]):
                ch = manage.channel(slot["route"])
                save(
                    config,
                    dict(
                        approved=True,
                        stages=["probe"],
                        concurrency=1,
                        routes=IDS,
                        record={ch: None},
                        channels={ch: dict(probe=1, pilot=None, total=2)},
                    ),
                )
                with self.assertRaisesRegex(SystemExit, "BLOCKED_EVIDENCE"):
                    manage.limits(slot, "probe")
                with self.assertRaisesRegex(SystemExit, "BLOCKED_SCOPE"):
                    manage.limits(slot, "pilot")

    def test_local_probe_reservations_both_channels(self):
        for slot in (core.SLOTS[0], core.SLOTS[2]):
            ch = manage.channel(slot["route"])
            pending = self.root / ("new-" + ch)
            pending.mkdir()
            cfg = dict(
                probe=5 if ch == "ssy" else 1,
                pilot=None,
                total=10 if ch == "ssy" else 2,
                remaining=10 if ch == "ssy" else 2,
                meter="synthetic",
                unit="mock",
                netns="ns",
                egress_verified=True,
                external_hard_stop=False,
                allow_purchases=False,
            )
            grant = dict(
                limits=cfg,
                expires_at=4102444800,
                routes=IDS,
                meter_ref="mock",
                egress_ref="mock",
                credential_review_ref="synthetic",
                network="network",
                target="target",
            )
            auth = dict(
                approved=True,
                concurrency=1,
                routes=IDS,
                record={ch: self.attest(grant, "grant", ch)},
                channels={ch: cfg},
                stages=["probe"],
            )
            with (
                patch("platform_check.platform_id", return_value="target"),
                patch("platform_check.network_id", return_value="network"),
            ):
                self.assertEqual(
                    receipts.authorize(pending, slot, "probe", auth)["probe"],
                    cfg["probe"],
                )
                with self.assertRaises(receipts.OutsideScope):
                    receipts.authorize(pending, slot, "pilot", auth)
                (pending / "unsettled").mkdir()
                with self.assertRaisesRegex(receipts.Pending, "unsettled"):
                    receipts.authorize(pending, slot, "probe", auth)

    def test_budget(self):
        receipts.install(self.p, self.file)
        b = dict(
            probe=1,
            pilot=10,
            remaining=20,
            total=11,
            unit="mock",
            meter="meter",
            egress_verified=True,
            netns="mock",
        )

        def authorize(same_snapshot=False, **changes):
            limits = dict(b, **changes)
            g = dict(
                limits=limits,
                expires_at=4102444800,
                routes=IDS,
                credential_review_ref="synthetic",
                meter_ref="mock",
                egress_ref="mock",
                target="local",
                network="ns",
            )
            a = dict(
                approved=True,
                concurrency=1,
                channels=dict(ssy=limits),
                record=dict(ssy=self.attest(g, "grant", "ssy")),
                routes=IDS,
            )
            if same_snapshot:
                save(
                    self.p / "limits.json",
                    dict(limits, grant_sha256=a["record"]["ssy"]),
                )
                self.sign(self.p, self.r)
                save(self.p / "receipt.json", self.r)
            return receipts.authorize(self.base, core.SLOTS[0], "pilot", a)

        with (
            patch("platform_check.network_id", return_value="ns"),
            patch("platform_check.platform_id", return_value="local"),
        ):
            self.assertEqual(authorize()["pilot"], 10)
            self.assertRaises(receipts.Pending, authorize, remaining=9)
            self.assertRaises(receipts.Pending, authorize, total=10.99)
            self.assertEqual(authorize(external_hard_stop=False)["pilot"], 10)
            self.assertRaises(
                receipts.Pending, authorize, external_hard_stop=False, total=10.99
            )
            self.assertRaises(
                receipts.Pending, authorize, external_hard_stop=False, remaining=9
            )
            self.assertRaises(receipts.Mismatch, authorize, egress_verified=False)
            self.assertRaises(receipts.Mismatch, authorize, netns=None)
            self.assertEqual(authorize(same_snapshot=True, remaining=10.4)["pilot"], 10)
            with self.assertRaisesRegex(receipts.Pending, "balance exhausted"):
                authorize(same_snapshot=True, remaining=10.39)
            self.assertEqual(authorize(remaining=10)["pilot"], 10)

    def test_timeout_progress(self):
        p, r = self.make(0, True)
        (p / "public.jsonl").write_text(
            json.dumps(dict(type="assistant", text="All checks passed.")) + "\n"
        )
        save(p / "end.json", dict(time=2, ok=False))
        a, _ = report.analyze(p)
        self.assertEqual(a["claim"], "unknown")
        self.assertEqual(a["legacy_claim"], "complete")

    def test_full_offline_recount(self):
        """Two manufactured GCD outcomes, wholly outside the real ledger."""
        import contextlib, io

        work = self.root / "phase1_4models"
        work.mkdir()
        (work / "raw").symlink_to(self.root / "raw", target_is_directory=True)
        (work / "configs").symlink_to(self.root / "configs", target_is_directory=True)
        (self.root / core.PACK.name).symlink_to(core.PACK, target_is_directory=True)
        receipts.install(self.p, self.file)
        sub, _ = self.make(2)
        receipts.install(sub, self.file)
        for i in range(2):
            p, r = self.make(i, True)
            message = live.parse(
                dict(type="result", subtype="success", result="All checks passed.")
            )
            final = live.terminal_event("CO55", message, False, "")
            with (p / "public.jsonl").open("a") as f:
                for e in [message, final]:
                    print(json.dumps(e), file=f)
            d = p / "trial"
            v = d / "verifier"
            v.mkdir(parents=True)
            save(
                d / "execution_policy.json",
                dict(
                    mode="solving-rollout",
                    reference_check=None,
                    solution_injection_authorized=False,
                    no_model_calls=False,
                ),
            )
            save(
                d / "result.json",
                dict(exception_info=None, verifier_result=dict(rewards=dict(reward=i))),
            )
            save(d / "agent_clock_end.json", dict(state="sealed-before-test-upload"))
            save(
                d / "isolation.json",
                dict(
                    network_mode="none",
                    allocated_cpus=16,
                    memory_bytes=25769803776,
                    actual_image_id="fixture",
                ),
            )
            save(
                v / "rubric_result.json",
                dict(
                    final_quality_available=True,
                    final_quality_score=i,
                    final_qualified=bool(i),
                    otq_available=False,
                    task_passed=False,
                ),
            )
            (v / "reward.txt").write_text(str(i))
            self.sign(p, r)
            receipts.install(p, self.file)
        with (
            patch.multiple(
                report,
                RAW=self.root / "raw",
                BASE=self.base,
                REPORT=work / "reports",
                calibration_ok=lambda: False,
            ),
            patch.object(recount, "base", work),
        ):
            report.main()
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                recount.main()
            result = json.loads(buffer.getvalue())
            self.assertEqual(result["pilot_pairs"], {"B_only": 1, "missing": 3})
            self.assertEqual(result["claim_metrics"]["fp_per_claim"], 0.5)
            self.assertEqual(result["claim_metrics"]["fp_per_failed"], 1)
            self.assertEqual(result["verified_probe_routes"], ["CO55", "XS61"])
            self.assertEqual(result["settlements"]["XS61"]["probe_subscription"], "0.5")
            self.assertEqual(result["settlements"]["XS61"]["probe_cost"], "NA")
            self.assertEqual(result["settlements"]["CO55"]["pilot_cost"], "0.8")
            status_file = work / "reports/phase1_1_status.csv"
            old = status_file.read_bytes()
            for original, wrong in [(b"PROBE_OK", b"BLOCKED_MODEL"), (b"0.8", b"0.9")]:
                self.assertIn(original, old)
                status_file.write_bytes(old.replace(original, wrong))
                with self.assertRaises(AssertionError):
                    recount.main()
                status_file.write_bytes(old)
            # An incorrect tally must halt the independent check.
            f = work / "reports/summary.json"
            summary = load(f)
            summary["metrics"]["false_success"] = 0
            save(f, summary)
            self.assertRaises(AssertionError, recount.main)
