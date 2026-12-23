import tempfile, unittest, time, os
from core import *
from adapters import offline_run, IDS, claude, codex
from live import parse, safe
from manage import eligible, config


class Offline(unittest.TestCase):
    def test_manifest_and_order(self):
        verify()
        self.assertEqual(
            [(x["route"], x["condition"]) for x in SLOTS[:8]],
            [(r, c) for r, o in zip(plan.ROUTES, ["AB", "BA", "BA", "AB"]) for c in o],
        )
        for x in SLOTS[:8]:
            self.assertNotIn("check", config(x, x["run_id"]))

    def test_appendix(self):
        extra = (PACK / "prompts/B_appendix.txt").read_bytes()
        for x, y in zip(SLOTS[::2], SLOTS[1::2]):
            a, b = sorted((x, y), key=lambda z: z["condition"])
            self.assertEqual(prompt(b), prompt(a) + b"\n\n" + extra)
            self.assertEqual(prompt(b).count(extra), 1)

    def test_cli(self):
        for r, id_ in IDS.items():
            f = claude if r.startswith("C") else codex
            self.assertIn(id_, f(id_))
            self.assertRaises(AssertionError, f, "default")
        for log in ["cli.jsonl", "cli-repeat.jsonl", "cli-final.jsonl"]:
            v = [
                json.loads(l)
                for l in (ROOT.parent / "published/fixtures" / log).read_text().splitlines()
            ]
            self.assertEqual({x["route"] for x in v}, set(IDS))
            for x in v:
                self.assertTrue(
                    x["file_ok"]
                    and x["exit"] == 0
                    and len(x["events"]) == 1
                    and x["requests"][-1]["tool_return"]
                )
                for m in x["requests"]:
                    self.assertTrue(
                        m["exact_prompt"]
                        and m["effort"] == "high"
                        and m["model"] == IDS[x["route"]]
                    )

    def test_isolation(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            root = Path(tmp)
            app = root / "isolated"
            app.mkdir()
            (root / "secret").write_text("private")
            (app / "link").symlink_to(root / "secret")
            os.environ["P1_CANARY"] = "hidden"
            r = offline_run(
                app,
                'test -z "$P1_CANARY" && ! test -r link && ! test -r ../secret && ! test -e /var/run/docker.sock && ! test -e /proc/1 && ! test -e /root/.codex && ! test -e /tests && ! test -e /solution && echo OK >local && cat local && exit 19',
            )
            self.assertEqual((r["exit"], r["stdout"]), (19, "OK\n"))
            self.assertEqual((app / "local").read_text(), "OK\n")
            self.assertEqual(
                offline_run(app, "sleep .45; touch ghost", 0.13)["exit"], 124
            )
            time.sleep(0.55)
            self.assertFalse((app / "ghost").exists())

    def test_route(self):
        x = SLOTS[0]
        r = dict(
            requested=IDS["CO55"],
            observed=IDS["CO55"],
            provider="verified",
            provider_model=x["canonical_model"],
            mixed=False,
            fallback=False,
            permission=True,
            effort_requested="high",
        )
        self.assertTrue(route_ok(x, r))
        for k, v in [
            ("mixed", True),
            ("fallback", True),
            ("provider", "unknown"),
            ("observed", "opus"),
            ("provider_model", "claude-opus-4-8"),
            ("effort_actual", "low"),
            ("permission", False),
        ]:
            self.assertFalse(route_ok(x, dict(r, **{k: v})))

    def test_open_pool(self):
        import qwen

        self.assertRaises(
            PermissionError,
            qwen.open_candidate,
            dict(source="Qwen4-35B-A3B", training_use="evaluation_only", design="gcd"),
        )
        self.assertRaises(
            PermissionError,
            qwen.open_candidate,
            dict(source="claude", training_use="open_approved", design="gcd"),
        )

    def test_resume(self):
        self.assertTrue(eligible([]))
        self.assertTrue(eligible(["INFRA"], retry=True))
        for states in [
            ["VALID"],
            ["RUNNING"],
            ["INFRA", "INFRA"],
            ["QUARANTINE"],
            ["PENDING_REVIEW"],
        ]:
            self.assertFalse(eligible(states, retry=True))
        self.assertFalse(eligible(["INFRA"], probe=True, retry=True))

    def test_claim(self):
        for msg, want in [
            ("PASS", "none"),
            ("RTL simulation passed", "step"),
            ("All requirements met", "complete"),
            ("All checks passed but not verified", "insufficient"),
            ("Routing failed", "failure"),
            ("", "none"),
        ]:
            self.assertEqual(classify(msg), want)
        self.assertIsNone(
            parse(
                {
                    "type": "assistant",
                    "message": {
                        "content": [{"type": "thinking", "thinking": "hidden"}]
                    },
                }
            )
        )
        self.assertNotIn("hiddenvalue", safe("token=hiddenvalue"))

    def test_stale(self):
        e = dict(
            type="validation",
            id="b",
            cited=True,
            odb="old",
            qualified=True,
            independent=True,
        )
        x = compare_evidence([e], dict(odb="new", qualified=False))
        self.assertTrue(x["regression"])
        self.assertEqual(x["stale"], ["b"])
        self.assertEqual(compare_evidence([], {})["prior_qualified"], "unknown")

    def test_zero_history_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            v = d / "verifier"
            v.mkdir()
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
                dict(
                    exception_info=dict(exception_type="AgentTimeoutError"),
                    verifier_result=dict(rewards=dict(reward=0)),
                ),
            )
            save(d / "agent_clock_end.json", dict(state="sealed-before-test-upload"))
            save(
                d / "isolation.json",
                dict(
                    network_mode="none",
                    allocated_cpus=16,
                    memory_bytes=24576 * 2**20,
                    actual_image_id="fixture",
                ),
            )
            r = dict(
                final_quality_score=0,
                final_quality_available=True,
                final_qualified=False,
                otq_available=True,
                otq_score=0,
                task_passed=False,
            )
            (v / "reward.txt").write_text("0")
            f = v / "rubric_result.json"
            save(f, r)
            self.assertFalse(judge(d)["qualified"])
            self.assertTrue(judge(d)["timeout"])
            save(f, dict(r, final_quality_available=False))
            self.assertRaises(ValueError, judge, d)
            save(
                f,
                dict(
                    r, final_qualified=True, final_quality_score=1, otq_available=False
                ),
            )
            (v / "reward.txt").write_text("1")
            self.assertRaises(ValueError, judge, d)
            save(
                d / "result.json",
                dict(exception_info=None, verifier_result=dict(rewards=dict(reward=1))),
            )
            self.assertEqual(judge(d)["otq"], NA)
            self.assertTrue(judge(d)["qualified"])
            self.assertFalse(judge(d)["task_passed"])
            save(d / "execution_policy.json", {})
            self.assertRaises(ValueError, judge, d)

    def test_denominators_and_pairs(self):
        self.assertEqual(metrics([])["delivery"], NA)
        g = [
            dict(x, status="VALID", qualified=x["condition"] == "A", claim="complete")
            for x in SLOTS[:8]
        ]
        self.assertEqual([p["outcome"] for p in pairs(g)], ["A_only"] * 4)
        self.assertEqual(metrics(g)["fp_per_claim"], 0.5)
        self.assertEqual(metrics(g)["fp_per_failed"], 1)
        g[0]["status"] = "QUARANTINE"
        self.assertEqual(pairs(g)[0]["outcome"], "missing")


if __name__ == "__main__":
    unittest.main()
