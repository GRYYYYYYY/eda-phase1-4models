"""Ephemeral two-call fixtures. No real credentials, owner records or model calls."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import co55_evidence
import core
import manage
import owner_probe
import receipts
import recount
from adapters import IDS
from ssy_billing import fingerprint as digest


class OwnerSettlement(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.vault = self.root / "configs/private"
        self.vault.mkdir(parents=True)
        self.enterContext(patch.object(receipts, "PRIVATE", self.vault))
        self.enterContext(patch.object(recount, "base", self.root))
        self.p = self.root / "raw/attempts/probe-CO55-synthetic"
        self.p.mkdir(parents=True)
        start = self.start = dict(
            attempt=self.p.name,
            stage="probe",
            channel="ssy",
            run_id="probe-CO55",
            route="CO55",
            requested=IDS["CO55"],
            canonical_model=core.plan.ROUTES["CO55"][2],
            effort="high",
            input_sha256=core.plan.sha(manage.PROBE_PROMPT),
            commit=core.plan.PIN,
        )
        core.save(self.p / "start.json", start)
        self.owner = dict(
            kind="project_owner_direct",
            stage="probe",
            channel="ssy",
            route="CO55",
            requested=start["requested"],
            effort="high",
            concurrency=1,
            attempts=1,
            training_use="evaluation_only",
            endpoint=owner_probe.ENDPOINT,
            approved=True,
            independent_review=False,
            pilot_authorized=False,
            allow_retry=False,
            allow_fallback=False,
            budget=dict(meter="fixture", probe=1, total=1, unit="CNY"),
        )
        self.decision = self.vault / "co55-owner-probe.json"
        core.save(self.decision, self.owner)
        self.decision.chmod(0o600)
        seal = receipts.pin(self.decision)
        core.save(
            self.p / "limits.json",
            dict(
                self.owner["budget"],
                target="test",
                network="test",
                exploratory=True,
                independent_review=False,
                authority="project_owner_direct",
                owner_probe_sha256=seal,
                restricted_bridge=dict(
                    key_location="host_only",
                    endpoint=owner_probe.ENDPOINT,
                    target="test",
                    network="test",
                ),
            ),
        )
        nonce = digest("fixture")
        core.save(
            self.p / "probe_check.json",
            dict(match=True, input_sha256=nonce, file_sha256=digest(nonce + "\n")),
        )
        core.save(
            self.p / "end.json",
            dict(ok=True, probe_check_sha256=receipts.pin(self.p / "probe_check.json")),
        )
        (self.p / "public.jsonl").write_text(
            json.dumps(dict(type="tool", exit=0))
            + "\n"
            + json.dumps(
                dict(type="final", confirmed=True, text=nonce, truncated=False)
            )
            + "\n"
        )
        record = self.record = dict(
            channel="ssy",
            attempt=self.p.name,
            request_id="synthetic-session",
            unit="CNY",
            cost=0.03,
            calls=2,
            effort_requested="high",
            permission=True,
            mixed=False,
            fallback=False,
            provider="synthetic",
            provider_model=start["canonical_model"],
            requested=start["requested"],
            observed=start["requested"],
            client_version=receipts.version("CO55"),
            tool_return_verified=True,
        )
        requests = []
        bills = []
        for i in (1, 2):
            post = dict(
                seq=i,
                sent_at=2 * i,
                prior_tool_result=i == 2,
                body_sha256=digest("body" + str(i)),
                returns_success=i == 2,
            )
            msg = digest("message" + str(i))
            core.save(self.p / f"post-{i}.json", post)
            core.save(
                self.p / f"response-{i}.json",
                dict(
                    post,
                    status=200,
                    sse=True,
                    stream_complete=True,
                    finished_at=2 * i + 1,
                    observed=start["requested"],
                    stop_reason="tool_use" if i == 1 else "end_turn",
                    message_sha256=msg,
                    response_sha256=digest("response" + str(i)),
                    request_refs={},
                    usage={},
                ),
            )
            ref = digest("request" + str(i))
            requests.append(
                dict(
                    sequence=i,
                    message_sha256=msg,
                    request_sha256=ref,
                    provider="synthetic",
                    provider_model=start["canonical_model"],
                    mixed=False,
                    fallback=False,
                )
            )
            bills.append(
                dict(
                    request_sha256=ref,
                    record_type="bill",
                    is_byok=False,
                    display_total_amount=100000 * i,
                    model_name=start["requested"],
                )
            )
        self.proof = dict(
            kind="ssy_owner_probe_receipt",
            owner_probe_sha256=seal,
            origin_ref="synthetic-only",
            independent_review=False,
            start_sha256=receipts.pin(self.p / "start.json"),
            end_sha256=receipts.pin(self.p / "end.json"),
            trace_sha256=receipts.pin(self.p / "public.jsonl"),
            limits_sha256=receipts.pin(self.p / "limits.json"),
            record=record,
            session=dict(
                attempt=self.p.name,
                route="CO55",
                complete=True,
                request_sha256=digest(record["request_id"]),
                requests=requests,
            ),
            bill_pages=[
                dict(
                    code=0,
                    data=dict(
                        page=1, total=2, total_pages=1, list_type="bill", results=bills
                    ),
                )
            ],
        )

    def bundle(self):
        path = self.vault / "temp"
        core.save(path, self.proof)
        path.chmod(0o600)
        key = receipts.pin(path)
        path.rename(self.vault / (key + ".json"))
        return dict(self.record, proof_ref=key)

    def reject(self):
        record = self.bundle()
        with self.assertRaises(ValueError):
            receipts.validate(self.p, record)
        self.assertFalse(recount.audit_proof(self.p, self.start, record))
        self.assertFalse((self.p / "receipt.json").exists())

    def test_complete_provider_evidence(self):
        r = self.bundle()
        self.assertTrue(recount.audit_proof(self.p, self.start, r))
        self.assertTrue(recount.confirmed_probe(self.p, self.start, r))
        self.assertEqual(str(receipts.validate(self.p, r)), "0.03")
        f = self.root / "receipt.local.json"
        core.save(f, r)
        self.assertEqual(receipts.install(self.p, f), "IMPORTED")
        self.assertEqual(manage.status(self.p), "PROBE_OK")
        self.assertFalse((self.vault / "reviewed.json").exists())

    def test_time_and_usage_never_settle(self):
        info = co55_evidence.lookup(self.p)
        self.assertEqual(info["purpose"], "locate_only")
        self.assertNotIn(self.p.name, json.dumps(info))
        self.proof["session"]["requests"][0].pop("message_sha256")
        self.reject()

    def test_bad_mapping(self):
        self.proof["session"]["requests"][0]["message_sha256"] = digest("different")
        self.reject()

    def test_duplicate_bill(self):
        rows = self.proof["bill_pages"][0]["data"]["results"]
        rows[0]["request_sha256"] = rows[1]["request_sha256"]
        self.reject()

    def test_partial_bill(self):
        self.proof["bill_pages"][0]["data"]["total_pages"] = 2
        self.reject()

    def test_inaccurate_charge(self):
        self.record["cost"] = 0.031
        self.reject()

    def test_unapproved_provider_switch(self):
        self.proof["session"]["requests"][1]["fallback"] = True
        self.reject()

    def test_no_implied_reviewer(self):
        self.proof["independent_review"] = True
        self.reject()

    def test_scope_never_extends_to_pilot(self):
        self.start.update(
            stage="pilot",
            run_id=core.SLOTS[0]["run_id"],
            input_sha256=core.SLOTS[0]["user_prompt_sha256"],
        )
        core.save(self.p / "start.json", self.start)
        self.proof["start_sha256"] = receipts.pin(self.p / "start.json")
        self.reject()

    def test_changed_owner_decision(self):
        core.save(self.decision, dict(self.owner, approved=False))
        self.reject()

    def test_duplicate_message_id_cannot_cover_two_calls(self):
        path = self.p / "response-2.json"
        ref = core.load(self.p / "response-1.json")["message_sha256"]
        core.save(path, dict(core.load(path), message_sha256=ref))
        self.proof["session"]["requests"][1]["message_sha256"] = ref
        self.reject()

    def test_locating_ledger_never_installs_receipt(self):
        self.assertEqual(
            co55_evidence.lookup(self.p)["accounting_status"], "PENDING_REVIEW"
        )
        self.assertFalse((self.p / "receipt.json").exists())
        self.assertFalse((self.vault / "reviewed.json").exists())

    def test_owner_record_and_complete_export_both_required(self):
        r = self.bundle()
        (self.vault / (r["proof_ref"] + ".json")).unlink()
        with self.assertRaises(receipts.Pending):
            receipts.validate(self.p, r)

    def test_one_sided_session_cannot_settle(self):
        self.proof["session"]["requests"].pop()
        page = self.proof["bill_pages"][0]["data"]
        page["results"].pop()
        page["total"] = self.record["calls"] = 1
        self.record["cost"] = 0.01
        self.reject()
