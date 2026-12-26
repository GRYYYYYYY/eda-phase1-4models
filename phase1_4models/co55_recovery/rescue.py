"""Recover a bound workpoint from a stopped VM without mounting or modifying its disk."""

import argparse
import fcntl
import json
import re
import subprocess
from pathlib import Path

from .checkpoint import LIMIT, atomic, digest, encode, unpack


def load(p):
    if p.is_symlink() or not p.is_file():
        raise ValueError("expected a local regular file")
    return json.loads(p.read_bytes())


def extract(runtime, member, output, disk=False):
    if not re.fullmatch("[A-Za-z0-9]{1,19}", member):
        raise ValueError("bad member")
    with (runtime / "active.lock").open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        vm = runtime / member
        binding = load(vm / "binding.json")
        attempt = binding["attempt"]
        if (
            not re.fullmatch("p1v2-gcd-CO55-r1-[AB]-[0-9a-f]{12}", attempt)
            or binding["start"]["attempt"] != attempt
        ):
            raise ValueError("bad binding")
        if binding["mode"] not in ("test", attempt.split("-")[-2]):
            raise ValueError("wrong arm")
        records = sorted(
            vm.glob("boundary-*.json"),
            key=lambda f: int(f.stem.split("-")[1]),
            reverse=True,
        )
        row = next((load(f) for f in records if load(f)["point"]), None)
        if (
            not row
            or row["attempt"] != attempt
            or row["in_flight"] != 0
            or row["fixture"] != (binding["mode"] == "test")
        ):
            raise ValueError("no acknowledged snapshot")
        sha = row["point"]
        if not re.fullmatch("[0-9a-f]{64}", sha):
            raise ValueError("bad digest")
        rel = Path("attempts") / attempt / "recovery" / (sha + ".point")
        if disk:
            scratch = Path((runtime / "scratch").read_text().strip())
            image = scratch / (member + ".out")
            if (
                scratch.resolve() != scratch
                or scratch.parent != Path("/tmp")
                or not scratch.name.startswith("co55-check-")
                or image.is_symlink()
                or not image.is_file()
                or image.stat().st_uid < 200000
            ):
                raise ValueError("bad scratch")
            # Refuse to read an active QEMU disk even if the launcher was killed.
            with image.open("r+b") as f:
                # An exclusive POSIX lock needs a writable descriptor. No write calls.
                fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                uid = image.stat().st_uid
                with subprocess.Popen(
                    ["/usr/sbin/debugfs", "-R", "cat /" + str(rel), str(image)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    user=uid,
                    group=uid,
                    extra_groups=[],
                    cwd="/",
                    env={"PATH": "/usr/bin:/bin"},
                ) as proc:
                    raw = proc.stdout.read(2 * LIMIT + 1)
                    if len(raw) > 2 * LIMIT:
                        proc.kill()
                        raise ValueError("oversize")
                    if proc.wait(timeout=30):
                        raise ValueError("disk read")
        else:
            path = vm / "raw" / rel
            if path.resolve() != path.absolute() or path.stat().st_size > 2 * LIMIT:
                raise ValueError("bad export")
            raw = path.read_bytes()
        if digest(raw) != sha:
            raise ValueError("checkpoint hash mismatch")
        identity = json.loads(raw)["identity"]
        if any(
            identity[k] != binding["start"][k]
            for k in (
                "attempt",
                "run_id",
                "canonical_model",
                "commit",
                "effort",
                "route",
                "input_sha256",
            )
        ):
            raise ValueError("trial mismatch")
        if identity["context"] != load(runtime / "calibration.json")["context"]:
            raise ValueError("wrong design")
        progress, files = unpack(raw, identity, sha)
        if (
            progress["completed_tools"] != row["tool"]
            or progress["native_session"] is not False
        ):
            raise ValueError("progress mismatch")
        output.mkdir(mode=0o700)
        atomic(output / "work.point", raw)
        atomic(
            output / "index.json",
            encode(
                dict(
                    identity=identity,
                    point=sha,
                    boundary=row,
                    members={k: digest(v) for k, v in files.items()},
                    allow_post=False,
                    requires_fresh_ledger_reconciliation=True,
                )
            ),
        )
        return len(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("member")
    parser.add_argument("output", type=Path)
    parser.add_argument("--disk", action="store_true")
    args = parser.parse_args()
    print("verified files", extract(args.runtime, args.member, args.output, args.disk))
