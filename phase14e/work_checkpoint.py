"""Offline, evaluation-only GCD work snapshots. Never a credential or permission to POST."""

import base64
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

LIMIT = 256 << 20
PATH = re.compile(
    r"(?:constraint\.sdc|model/[a-zA-Z0-9_][a-zA-Z0-9_.-]*\.py|(?:src|flow|tb|out)/(?:[a-zA-Z0-9_][a-zA-Z0-9_.-]*/)*[a-zA-Z0-9_][a-zA-Z0-9_.-]*\.(?:v|vh|sv|svh|tcl|py|sp|spice|sh|sdc|constr|log|json|def|odb|spef|sdf|rpt|lef|lib|gds|txt|hex|mem))"
)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(obj):
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def verify_files(files):
    if len(files) > 2048 or sum(map(len, files.values())) > LIMIT:
        raise ValueError("snapshot limit")
    for name, data in files.items():
        if not PATH.fullmatch(name) or len(name) > 240 or not isinstance(data, bytes):
            raise ValueError("invalid snapshot member")


def pack(identity, progress, files):
    verify_files(files)
    record = dict(
        version=1,
        identity=identity,
        progress=progress,
        training_use="evaluation_only",
        official_resume=False,
        allow_post=False,
        files={k: base64.b64encode(v).decode() for k, v in files.items()},
    )
    return encode(record)


def unpack(raw, expected, sha):
    if not sha or digest(raw) != sha:
        raise ValueError("snapshot digest")
    obj = json.loads(raw)
    if (
        obj["identity"] != expected
        or obj["version"] != 1
        or obj["official_resume"] is not False
        or obj["allow_post"] is not False
        or obj["training_use"] != "evaluation_only"
    ):
        raise ValueError("snapshot binding")
    files = {k: base64.b64decode(v, validate=True) for k, v in obj["files"].items()}
    verify_files(files)
    return obj["progress"], files


def atomic(path, data):
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            Path(f.name).unlink(missing_ok=True)
