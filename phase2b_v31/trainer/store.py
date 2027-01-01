"""Single-writer private arm state. A pointer rename is the only commit point."""
import copy
import fcntl
import json
import os
import random
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import torch

from .student import canonical, checksum, digest, fingerprint, install, require, trainable
from .update import snapshot


def atomic(path, writer, exclusive=False):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            writer(tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            if exclusive:
                os.link(name, path)
                name.unlink()
            else:
                os.replace(name,path)
            dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        finally:
            name.unlink(missing_ok=True)


def save_json(path, value, exclusive=False):
    payload = (canonical(value)+"\n").encode()
    atomic(path, lambda f:f.write(payload), exclusive)


def load_json(path):
    return json.loads(Path(path).read_text())


def once(path, value):
    if path.exists():
        require(digest(load_json(path)) == digest(value), "transaction identity changed")
        return False
    save_json(path, value, exclusive=True)
    return True


def rng_state():
    return dict(python=random.getstate(), torch=torch.get_rng_state(),
                cuda=torch.cuda.get_rng_state() if torch.cuda.is_available() else None)


def rng_restore(s):
    random.setstate(s["python"])
    torch.set_rng_state(s["torch"])
    if s["cuda"] is not None:
        torch.cuda.set_rng_state(s["cuda"])


def state(m, opt, bind, step):
    weights = snapshot(m)
    return dict(weights=weights, fingerprint=fingerprint(weights), optimizer=opt.state_dict(),
                rng=rng_state(), scaler=None, schedule="constant", bind=bind, step=step)


def restore_state(m, opt, s, bind):
    require(s["bind"] == bind and fingerprint(s["weights"]) == s["fingerprint"], "resume identity")
    install(m,s["weights"])
    # AdamW may alias CPU tensors on load. Replays require immutable starting moments.
    opt.load_state_dict(copy.deepcopy(s["optimizer"]))
    require(all(int(st["step"]) == s["step"] for st in opt.state.values()) and
            (s["step"] == 0 or len(opt.state) == len(trainable(m))), "optimizer cursor")
    opt.zero_grad(set_to_none=True)
    rng_restore(s["rng"])


def save_tensor(path, obj):
    atomic(path, lambda f:torch.save(obj, f))
    return checksum(path)


def read_tensor(path, sha):
    require(checksum(path) == sha, "checkpoint checksum")
    return torch.load(path, map_location="cpu", weights_only=True)


def adapter(path, weights):
    from safetensors.torch import save
    atomic(path, lambda f:f.write(save(weights)))
    return checksum(path)


class Store:
    def __init__(self, root, bind, started_ns):
        self.bind, self.root = bind, Path(root)
        self.started_ns = started_ns
        self.ptr = self.root / "commit.json"

    @contextmanager
    def locked(self):
        self.root.mkdir(mode=0o700, exist_ok=True, parents=True)
        with (self.root/"writer.lock").open("a") as fd:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def load(self, m, opt):
        report = load_json(self.ptr)
        require(report["bind"] == self.bind and report["started_ns"] == self.started_ns, "arm collision")
        step = report["step"]
        require(report["file"] == f"slot{step%2}.pt" and len(report["events"]) == step, "cursor")
        payload = read_tensor(self.root/report["file"], report["sha256"])
        require(payload["step"] == step and payload["fingerprint"] == report["fingerprint"], "payload")
        restore_state(m, opt, payload, self.bind)
        return report

    def commit(self, m, opt, prev, event=None, audit=None, durable=False, tau=None):
        step = prev["step"]+1 if prev is not None else 0
        require((step==0) == (event is None), "transaction number")
        if prev is not None:
            require(prev == load_json(self.ptr) and event["step"] == step, "stale controller")
        else:
            require(not self.ptr.exists(), "already initialized")
        events = [] if prev is None else prev["events"][:]
        payload = state(m,opt,self.bind,step)
        dest = self.root / f"slot{step%2}.pt"
        sha = save_tensor(dest,payload)
        if durable or step%8 == 0:
            backup = self.root / f"verified/{step}.pt"
            with dest.open("rb") as src:
                atomic(backup, lambda f:shutil.copyfileobj(src, f, 8<<20))
            require(checksum(backup)==sha, "durable copy")
            test = read_tensor(backup,sha)
            require(fingerprint(test["weights"])==payload["fingerprint"] and test["step"]==step,
                    "cold copy")
        if audit is not None:
            evidence = self.root / f"audit/{step}.pt"
            event["audit_sha256"] = save_tensor(evidence,dict(audit,post=payload))
        if event is not None:
            event["checkpoint_sha256"] = sha
            event["elapsed_s"] = (time.time_ns()-self.started_ns)/1e9
            require(event["elapsed_s"] >= (events[-1]["elapsed_s"] if events else 0), "clock")
            events.append(event)
        tau_step = prev["tau_step"] if prev else None
        if tau and event and event["elapsed_s"] <= tau:
            tau_step = step
        if prev and tau_step and tau_step == prev["step"]:
            # Last step within the cap still lives in the opposite slot. Pin it now,
            # before the next update can overwrite that slot.
            pinned = self.root/f"verified/{tau_step}.pt"
            if not pinned.exists():
                with (self.root/prev["file"]).open("rb") as src:
                    atomic(pinned,lambda f:shutil.copyfileobj(src,f,8<<20))
            require(checksum(pinned)==prev["sha256"], "tau checkpoint")
        if prev:
            save_json(self.root/"previous.json",prev)
        report = dict(bind=self.bind, started_ns=self.started_ns, step=step, events=events, file=dest.name,
                      fingerprint=payload["fingerprint"], sha256=sha, tau_step=tau_step)
        save_json(self.ptr,report)
        return report
