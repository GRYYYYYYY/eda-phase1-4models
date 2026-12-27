"""Recompute the official context digest including staging modes."""

import hashlib
import json
import stat
from pathlib import Path

EXPECTED = "ea9610d8973f81ee7559dfa2c2d33d757ff14abedbce0614a1ca47bc578079ee"


def manifest(root):
    result = {}
    for f in sorted(root.rglob("*")):
        assert not f.is_symlink()
        item = dict(mode=stat.S_IMODE(f.stat().st_mode), type="directory" if f.is_dir() else "file")
        if f.is_file():
            item.update(sha256=hashlib.sha256(f.read_bytes()).hexdigest(), size=f.stat().st_size)
        result[str(f.relative_to(root))] = item
    return result


def digest(root):
    return hashlib.sha256(
        json.dumps(manifest(root), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def check(task):
    ctx = digest(task / "environment")
    assert ctx == EXPECTED, ctx
    expected = (Path(__file__).resolve().parent / "task.sha256").read_text().split()[0]
    assert digest(task) == expected
    print("CONTEXT_INPUTS_VERIFIED", ctx, expected, flush=True)
