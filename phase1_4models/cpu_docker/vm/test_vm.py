"""No notebooks, vendor software, uploads, or model calls."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from cpu_docker.vm.audit_vm import audit_clock, console


class ClockChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = self.path = Path(tmp.name)
        self.odb = p / "agent/checkpoint_inputs/iter_000/out/6_final.odb"
        self.odb.parent.mkdir(parents=True)
        self.odb.write_bytes(b"fake")
        self.digest = hashlib.sha256(b"fake").hexdigest()
        self.stamp = dict(
            seq=1,
            cpu_ns=7,
            mono_ns=9,
            sha256=self.digest,
            size=4,
            path="/logs/" + str(self.odb.relative_to(p)),
        )
        self.grade = dict(
            trajectory_horizon_cpu_ns=10,
            verified_history_count=1,
            admitted_history_count=1,
            history_envelope=[0, 1],
            otq_available=True,
            history_qualified_score=0.6,
            otq_score=0.6,
        )
        (p / "verifier").mkdir()
        (p / "verifier/final_checks.json").write_text(
            json.dumps(dict(input_odb_sha256=self.digest))
        )
        (p / "agent_clock_end.json").write_text(
            json.dumps(
                dict(
                    clock=dict(
                        trial_id=p.name + "__env",
                        allocated_cpus=16,
                        start=dict(cpu_ns=3, mono_ns=4),
                        end=dict(cpu_ns=13, mono_ns=16),
                    )
                )
            )
        )

    def check(self, oracle=True):
        (self.path / "verifier/stamps.jsonl").write_text(
            json.dumps(self.stamp) + "\n" if self.stamp else ""
        )
        (self.path / "verifier/rubric_result.json").write_text(json.dumps(self.grade))
        return audit_clock(self.path, oracle, self.digest)

    def test_positive_and_noop(self):
        self.assertEqual(self.check(), 0.6)
        self.grade.update(
            admitted_history_count=0,
            verified_history_count=0,
            otq_score=0,
            history_qualified_score=0,
            history_envelope=[0],
        )
        self.stamp = None
        self.assertEqual(self.check(False), 0)

    def test_unavailable_not_zero(self):
        self.grade["otq_available"] = False
        self.assertRaises(AssertionError, self.check)

    def test_wrong_area(self):
        self.grade["otq_score"] = 0.4
        self.assertRaises(AssertionError, self.check)

    def test_timestamp_order(self):
        for key, n in [("cpu_ns", 1), ("cpu_ns", 14), ("mono_ns", 17), ("mono_ns", 2)]:
            old = self.stamp[key]
            self.stamp[key] = n
            self.assertRaises(AssertionError, self.check)
            self.stamp[key] = old

    def test_missing_ledger(self):
        self.stamp = None
        self.assertRaises(AssertionError, self.check)

    def test_tampered_odb(self):
        self.odb.write_bytes(b"edit")
        self.assertRaises(AssertionError, self.check)

    def test_wrong_proc_and_stalled_clock(self):
        log = (
            "DOCKER_SMOKE_PASS\nCHECK_RC=0\nPower down\nprjquota\nCgroup Version: 2\noverlay 31457280 x\n1600000 100000\n25769803776\n4096\nPLATFORM "
            + "a" * 64
            + " PRIVATE_PROC True\n"
        )
        for content in (
            log.replace("True", "False"),
            log + "detected stalls",
            log.replace("4096", "4095"),
        ):
            (self.path / "console.log").write_text(content)
            self.assertRaises(AssertionError, console, self.path)


class ImageChecks(unittest.TestCase):
    def test_compose_identity_can_vary_but_not_content(self):
        from cpu_docker.vm.image_record import record, equivalent

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for drift in ("none", "entry", "label", "layer"):
                rows = []
                for trial in ("noop", "oracle"):

                    def change(key):
                        return trial == "oracle" and drift == key

                    config = {
                        "Labels": {
                            "com.docker.compose.project": (
                                "wrong" if change("label") else trial
                            )
                            + "__env"
                        },
                        "Cmd": ["change" if change("entry") else "same"],
                    }
                    buf = json.dumps(
                        dict(
                            config=config,
                            rootfs=dict(diff_ids=["b" if change("layer") else "a"]),
                            history=[{"created_by": "build"}],
                        )
                    ).encode()
                    image = "sha256:" + hashlib.sha256(buf).hexdigest()
                    rows.append(dict(trial=trial, image_id=image))
                    for kind, item in zip(("image", "cfg"), record(buf, image)):
                        (folder / f"{kind}-{image[7:17]}.json").write_text(
                            json.dumps(item)
                        )
                if drift == "none":
                    self.assertEqual(equivalent(rows, folder), 1)
                else:
                    self.assertRaises(AssertionError, equivalent, rows, folder)
