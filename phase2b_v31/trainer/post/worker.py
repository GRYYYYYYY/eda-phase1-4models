"""Formal one-arm worker. Only M controls jobs, account access, IPC, and the lease."""
from contextlib import contextmanager
from dataclasses import asdict
import fcntl
import gc
from pathlib import Path
import time

import torch

from .. import run, student
from ..live import REVISION
from ..online import D_ARMS
from ..slots import Course, ONLINE
from ..store import load_json, once, read_tensor, save_json
from ..student import STUDENT, checksum, digest, fingerprint, require, trainable
from ..update import policy, snapshot as take_snapshot
from .export import Exports, checked_head
from .plan import O, Plan, check_sha


def sources():
    here = Path(__file__).resolve().parent
    return {str(p.relative_to(here.parent)): checksum(p)
            for root in (here.parent, here) for p in root.glob("*.py") if not p.name.startswith("test_")}


def _no_verifier(*args, **kwargs):
    raise RuntimeError("offline arm attempted a tool call")


class Post(Exports):
    def __init__(self, plan: Plan, *, gpfs, manifest, select=None, verify=None, ask=None,
                 score=None, privileged=None, progress=None, snapshot="../cache/student",
                 input_hashes=None):
        require(isinstance(plan, Plan), "frozen student plan")
        self.plan = plan
        self.root = Path(gpfs).resolve(strict=True)
        require(self.root.is_dir(), "GPFS experiment root")
        self.work = self.root / "train" / plan.batch / "post"
        self.manifest = {k: manifest[k] for k in ("student", "revision", "shards", "precision", "context")}
        self.manifest["shards"] = dict(self.manifest["shards"])
        lane = self.manifest["precision"]
        require(self.manifest["student"] == STUDENT and self.manifest["revision"] == REVISION
                and self.manifest["context"] == plan.context and len(self.manifest["shards"]) == 33
                and all(check_sha(x) for x in self.manifest["shards"].values()), "base manifest")
        require(lane == plan.precision or (lane == "B16" and plan.b16), "precision not locked")
        self.base = run.identity(self.manifest)
        self.low = run.identity(dict(self.manifest, precision=plan.precision))
        self.snapshot = snapshot
        self.progress = progress
        self.callbacks = dict(select=select, verify=verify, ask=ask, score=score, privileged=privileged)
        self.input_hashes = dict(input_hashes or {})
        self.code = sources()
        self.m = self.t = self.clean = None
        self.lock = self.s0 = None

    def _report(self, **info):
        if self.progress is not None:
            self.progress(dict(batch=self.plan.batch, **info))

    @contextmanager
    def _writer(self):
        self.work.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.work / "worker.lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            require(self.code == sources(), "source changed during session")
            once(self.work / "plan.json", dict(plan=asdict(self.plan), base=self.low, code=self.code,
                                              input_hashes=self.input_hashes))
            yield

    def _device(self):
        require(torch.cuda.is_available() and torch.cuda.device_count() == 1 and
                str(torch.__version__).split("+")[0] == "2.10.0" and torch.version.cuda == "12.8",
                "GPU runtime lock")
        prop = torch.cuda.get_device_properties(0)
        require("H100" in prop.name and "MIG" not in prop.name and 75 <= prop.total_memory / 2**30 <= 81,
                "one approved H100 80GB")

    def _accept(self, m, t, clean):
        params = trainable(m)
        require(m.base_sha256 == self.base and self.base == run.identity(self.manifest), "base drift")
        require(params.keys() == clean.keys() and len(params) == 80 and all(
                p.is_cuda and p.requires_grad and p.dtype == torch.float32 and
                clean[k].dtype == p.dtype and clean[k].shape == p.shape for k, p in params.items()),
                "student precision or adapter layout")
        require(all(not v.count_nonzero() for k, v in clean.items() if k.endswith(".lora_B")),
                "warmup must not inherit a trained adapter")
        self.m, self.t = m, t
        self.clean = {k: v.detach().cpu().clone() for k, v in clean.items()}
        return dict(base_sha256=self.base, initial_sha256=fingerprint(self.clean))

    def load(self):
        """Fresh M-controlled worker. Never load a second base into the same instance."""
        require(self.m is None, "worker already loaded")
        self._device()
        with self._writer():
            start = time.time_ns()
            t = student.tokenizer(self.snapshot)
            m, info = student.load_student(self.snapshot, self.manifest, seed=17,
                                           progress=lambda x: self._report(**x))
            result = self._accept(m, t, take_snapshot(m))
            save_json(self.work / "loads" / f"{start}.json",
                      dict(info, **result, seconds=(time.time_ns()-start)/1e9), exclusive=True)
            return result

    def attach(self, live):
        """Borrow an existing Live base and its pristine pre-probe initialization."""
        require(self.m is None, "worker already loaded")
        self._device()
        live._ready()
        require(live.base == self.base and run.identity(live.manifest) == self.base, "live base mismatch")
        with self._writer():
            return self._accept(live.m, live.t, live.clean)

    def close(self):
        self.m = self.t = self.clean = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    def _guard_inputs(self, phase):
        paths = ["anchor/slots.py", "anchor/sft.jsonl"]
        if phase == "train":
            paths.extend(["anchor/curriculum.jsonl", "data/online.jsonl"])
        hashes = {name: checksum(name) for name in paths}
        if self.input_hashes:
            require(all(self.input_hashes.get(k) == v for k, v in hashes.items()), "A input lock")
        # Carry the SFT bank forward from the actual warmup even without external hashes.
        once(self.work / "anchors.json", {k: hashes[k] for k in paths[:2]})
        if phase == "train":
            once(self.work / "course.json", hashes)

    def _hooks(self, recipe):
        arm = recipe.arm
        allowed = ["select"]
        if arm in ONLINE:
            allowed.append("verify")
        if arm in D_ARMS:
            allowed.append("ask")
        if arm in O:
            allowed.append("score")
        if arm == "P+":
            allowed.append("privileged")
        require(all(callable(self.callbacks[k]) for k in allowed), "missing arm callback")
        hooks = {k: self.callbacks[k] for k in allowed}
        hooks.setdefault("verify", _no_verifier)
        select = hooks["select"]

        def barrier(event):
            key = event["key"]
            require(recipe.key(key["step"], key["policy_before"]) == key, "selection scope")
            self._report(stage="selection", arm=arm, seed=recipe.seed, step=key["step"],
                         policy_before=key["policy_before"])
            return select(event)

        hooks["select"] = barrier
        return hooks

    def _start(self, recipe, origin, hooks, stop_at, started_ns):
        # run.start uses the cwd for data and output. An independent GPFS output mount
        # uses its exact underlying Course / execute path without changing the process cwd.
        # For timed arms include the entire call, including the S0 read and input checks.
        if self.root == Path.cwd().resolve() and recipe.tau is None:
            return run.start(self.m, self.t, recipe, self.manifest, origin, hooks, stop_at)
        require(len(trainable(self.m)) == 80 and all(p.is_cuda for p in trainable(self.m).values()),
                "production device")
        course = Course(self.t, recipe.phase, recipe.context, recipe.seed)
        return run.execute(self.m, self.t, recipe, origin, hooks, course, self.root, stop_at, started_ns)

    def _run(self, recipe, origin, stop_at, start):
        require(self.m is not None and self.m.base_sha256 == recipe.base_sha256 == self.base ==
                run.identity(self.manifest), "load or attach matching precision")
        require(stop_at is None or (type(stop_at) is int and 1 <= stop_at <= recipe.steps), "stop step")
        hooks = self._hooks(recipe)
        self._guard_inputs(recipe.phase)
        info = dict(phase=recipe.phase, arm=recipe.arm, seed=recipe.seed, steps=recipe.steps,
                    lock_sha256=recipe.lock_sha256, started_ns=start)
        out = self.work / "attempts" / f"{start}.json"
        save_json(out, dict(info, state="running"), exclusive=True)
        self._report(stage="start", **info)
        try:
            self._start(recipe, origin, hooks, stop_at, start)
            head = checked_head(self.root, recipe)
            require(head["step"] == (stop_at or recipe.steps) and
                    policy(self.m, self.base) == head["events"][-1]["policy_after"], "live policy mismatch")
            events = head["events"]
            report = dict(info, state="committed", step=head["step"], complete=head["step"] == recipe.steps,
                          policy_after=events[-1]["policy_after"], tau_step=head["tau_step"],
                          elapsed_s=events[-1]["elapsed_s"], teacher_weight=sum(
                              e["metrics"]["counts"]["candidate_weight"] for e in events),
                          teacher_tokens=sum(e["metrics"]["counts"]["teacher_tokens"] for e in events),
                          sent=sum(b.get("send_seq") is not None for e in events for b in e["blocks"]),
                          transitions=sum(e["transitions"] for e in events),
                          effective_steps=sum(e["effective"] for e in events),
                          audit_steps=[e["step"] for e in events if "audit_sha256" in e])
            save_json(out, report)
        except BaseException as exc:
            save_json(out, dict(info, state="failed", kind=type(exc).__name__,
                                oom=isinstance(exc, torch.OutOfMemoryError), failed_ns=time.time_ns()))
            raise
        self._report(stage="finish", **report)
        return report, head

    def warmup(self, *, stop_at=None):
        """Only the formal SFT split. The same job may safely resume at the committed cursor."""
        start = time.time_ns()
        require(self.clean is not None and self.base == self.low, "low-precision base required")
        with self._writer():
            recipe = self.plan.recipe("S0", 17, self.low, fingerprint(self.clean))
            report, head = self._run(recipe, self.clean, stop_at, start)
            if report["complete"]:
                checkpoint = self._verified(recipe, head, 32)
                s0 = dict(s0_sha256=checkpoint["fingerprint"], policy_sha256=report["policy_after"],
                          checkpoint_sha256=head["sha256"], recipe=asdict(recipe),
                          plan_sha256=self.plan.sha256)
                once(self.work / "s0.json", s0)
                report.update(s0_sha256=s0["s0_sha256"], checkpoint_sha256=head["sha256"])
            return report

    def bind(self, lock_sha256, expected_s0_sha256, *, protocol_path=None):
        """M supplies the independently retained full protocol digest and S0 tensor digest."""
        check_sha(lock_sha256)
        check_sha(expected_s0_sha256)
        require(lock_sha256 != self.plan.prelock_sha256, "final lock must include S0")
        if protocol_path is not None:
            require(checksum(protocol_path) == lock_sha256, "protocol file digest")
        with self._writer():
            s0 = load_json(self.work / "s0.json")
            require(s0["s0_sha256"] == expected_s0_sha256 and s0["plan_sha256"] == self.plan.sha256,
                    "S0 or plan mismatch")
            recipe = self.plan.recipe("S0", 17, self.low, s0["recipe"]["origin_sha256"])
            require(asdict(recipe) == s0["recipe"], "S0 recipe mismatch")
            head = checked_head(self.root, recipe)
            payload = self._verified(recipe, head, 32)
            require(payload["fingerprint"] == expected_s0_sha256 and s0["checkpoint_sha256"] == head["sha256"]
                    and s0["policy_sha256"] == head["events"][-1]["policy_after"], "S0 payload mismatch")
            once(self.work / "lock.json", dict(lock_sha256=lock_sha256, s0_sha256=expected_s0_sha256,
                                               s0_receipt_sha256=checksum(self.work/"s0.json"),
                                               plan_sha256=self.plan.sha256))
            self.s0, self.lock = s0, lock_sha256
            return dict(lock_sha256=self.lock, s0_sha256=expected_s0_sha256)

    def train(self, arm, seed=17, *, stop_at=None):
        """One authorized arm and seed. Stop at eight for a prelocked extended pair."""
        start = time.time_ns()
        require(arm != "S0", "use warmup")
        with self._writer():
            recipe = self.recipe(arm, seed)
            require(recipe.precision == self.manifest["precision"], "wrong physical base")
            base_recipe = self.recipe("S0", 17)
            head = checked_head(self.root, base_recipe)
            init = self._verified(base_recipe, head, 32)
            require(init["fingerprint"] == recipe.origin_sha256, "common S0 required")
            summary, _ = self._run(recipe, init["weights"], stop_at, start)
            return summary
