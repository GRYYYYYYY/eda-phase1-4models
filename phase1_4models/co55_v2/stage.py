"""Rebuild the CO55 v2 transport in an empty directory. No grant, credentials or launch."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

PACKAGE = Path(__file__).resolve().parent
EVIDENCE = PACKAGE.parent / "evidence/p12"
EXTRA = {"budget.py": "budget_v2.py", "review_budget.py": "review_budget.py",
         "transport_tests.py": "test_offline.py", "fixture_v2.py": "fixture_v2.py",
         "dry_review.py": "dry_review.py"}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(folder):
    if not __debug__:
        raise RuntimeError("checks require Python assertions")
    folder = Path(folder)
    folder.mkdir(mode=0o700)
    (folder / "attempts").mkdir(mode=0o700)
    base = json.loads((PACKAGE / "base.json").read_bytes())
    for rel, (source, fingerprint) in base.items():
        path = EVIDENCE / source / rel
        if path.is_symlink() or sha(path) != fingerprint:
            raise ValueError(f"changed baseline: {rel}")
        output = folder / rel
        output.parent.mkdir(exist_ok=True, mode=0o700)
        shutil.copyfile(path, output)
    subprocess.run(["patch", "--quiet", "--batch", "--fuzz=0", "-p1"],
                   input=(PACKAGE / "runtime.patch").read_bytes(), cwd=folder, check=True)
    for rel, name in EXTRA.items():
        shutil.copyfile(PACKAGE / rel, folder / name)
    for path in folder.rglob("*.py"):
        compile(path.read_bytes(), str(path), "exec")
    targets = sorted(set(base) | set(EXTRA.values()))
    assert sorted(str(f.relative_to(folder)) for f in folder.rglob("*") if f.is_file()) == targets
    return {name: sha(folder / name) for name in targets}


def check(folder):
    with tempfile.TemporaryDirectory() as tmp:
        expected = build(Path(tmp) / "rebuild")
    for name, value in expected.items():
        path = folder / name
        if path.is_symlink() or sha(path) != value:
            raise ValueError(f"staging mismatch: {name}")
    return expected


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--stage", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    files = build(args.stage) if args.stage else check(args.check)
    print(json.dumps(files, indent=2))
