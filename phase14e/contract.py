"""Local fixture identities and the file primitives used by the admission checks."""

import hashlib
import json
import os
import tempfile
import time

MODEL = "fixture"
PIN = "offline"
SLOT = {c: "fixture-" + c for c in "AB"}
PROMPT = {c: hashlib.sha256(("fixture-" + c).encode()).hexdigest() for c in "AB"}


def check(test, msg):
    if not test:
        raise ValueError(msg)


def enc(obj):
    return json.dumps(
        obj, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def h(b):
    return hashlib.sha256(b).hexdigest()


def read(p):
    check(p.is_file() and not p.is_symlink(), "missing/linked file")
    return json.loads(p.read_bytes())


def put(p, v):
    # Commit the complete file once. Same-directory hard link prevents replacement.
    with tempfile.NamedTemporaryFile(dir=p.parent) as f:
        f.write(enc(v))
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name, p)
        fd = os.open(p.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_once(p, raw):
    with tempfile.NamedTemporaryFile(dir=p.parent) as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name, p)
        fd = os.open(p.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def append(f, obj):
    with f.open("ab") as fp:
        fp.write(enc(dict(ts=time.time(), **obj)) + b"\n")
        fp.flush()
        os.fsync(fp.fileno())


def bind(x):
    arm = x["arm"]
    check(
        x["fixture"] is True
        and x["attempt"].startswith(x["batch"] + "-" + arm + "-")
        and x["input_sha256"] == PROMPT[arm]
        and x["run_id"] == SLOT[arm]
        and x["commit"] == PIN
        and x["model"] == MODEL
        and x["training_use"] == "evaluation_only",
        "fixture_identity",
    )
    return h(enc(x))
