"""Exercise an isolated local CPU guest. Uses no account files or real network."""

import fcntl
import os
import pwd
import resource
import secrets
import subprocess as sp
import sys
import time
from pathlib import Path

os.umask(0o077)
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
assert __debug__ and os.getuid() == 0
out = Path(__file__).resolve().parent
root = out.parents[2]
assert root == Path(os.environ["ROOT"])
d = Path((out / "scratch").read_text().strip())
assert d.resolve() == d and d.parent == Path("/tmp") and d.name.startswith("co55-check-")
lock = (out / "active.lock").open("a")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
name = sys.argv[1]
assert name.isalnum() and len(name) < 20
results = out / name
results.mkdir()
uid = 200000 + secrets.randbelow(200000)
try:
    pwd.getpwuid(uid)
except KeyError:
    pass
else:
    raise ValueError("uid busy")


def cmd(*argv, **kw):
    return sp.run(argv, cwd=d, check=True, **kw)


cmd("tar", "-xf", "root.tar", "--no-same-owner")
check = results / "run-check.sh"
check.write_text(
    "#!/bin/bash\nset -eu\nexport PATH=/inputs/python/bin:$PATH\ndocker info >/dev/null\npython3.12 -u /guest_check.py\n"
)
ops = []
for p in (check, out / "guest_check.py", out / "inside.py", d / "params.json"):
    if p == check:
        ops.append("rm /run-check.sh")
    ops.append("write " + str(p) + " /" + p.name)
with (results / "stage-image.log").open("wb") as f:
    cmd(
        "debugfs",
        "-w",
        "-f",
        "-",
        "root.new",
        input=("\n".join(ops) + "\n").encode(),
        stdout=f,
        stderr=sp.STDOUT,
    )
for p in (check, out / "guest_check.py", out / "inside.py", d / "params.json"):
    assert (
        cmd("debugfs", "-R", "cat /" + p.name, "root.new", capture_output=True).stdout
        == p.read_bytes()
    )
cmd("truncate", "-s", "6G", name + ".out")
cmd("mkfs.ext4", "-q", "-F", "-m0", name + ".out")
for p in list((d / "bin").rglob("*")) + list((d / "fs").rglob("*")):
    assert not p.is_symlink()
    os.chown(p, uid, uid)
for f in [
    "bin",
    "fs",
    "docker.xfs",
    "root.new",
    "bzImage",
    "inputs.ext4",
    name + ".out",
]:
    os.chown(d / f, uid, uid)
os.chown(d, uid, uid)
argv = [
    "bin/loader",
    "--library-path",
    "bin/lib",
    "bin/qemu",
    "-nodefaults",
    "-no-user-config",
    "-no-reboot",
    "-display",
    "none",
    "-nic",
    "none",
    "-monitor",
    "none",
    "-serial",
    "stdio",
    "-machine",
    "pc",
    "-accel",
    "tcg,thread=multi,tb-size=512",
    "-smp",
    "16,sockets=1,cores=16,threads=1",
    "-m",
    "34G",
    "-cpu",
    "max",
    "-L",
    "bin/bios",
    "-kernel",
    "bzImage",
    "-device",
    "virtio-rng-pci",
    "-append",
    "root=/dev/vda rw rootwait init=/boot.sh panic=1 console=ttyS0,115200 loglevel=5 tsc=unstable clocksource=hpet mode=controls overlay.redirect_dir=1",
]
for i, path in enumerate(["root.new", name + ".out", "docker.xfs", "inputs.ext4"]):
    argv += [
        "-drive",
        f"if=none,format=raw,id=d{i},file={path}" + (",readonly=on" if i >= 3 else ""),
        "-device",
        f"virtio-blk-pci,drive=d{i}",
    ]
print("unprivileged VM, no NIC, no shared filesystem, no host services", flush=True)
with (results / "console.log").open("xb") as f:
    proc = sp.Popen(
        argv,
        cwd=d,
        env={
            "PATH": "/usr/bin:/bin",
            "LANG": "C",
            "QEMU_MODULE_DIR": str(d / "fs"),
            "HOME": str(d),
        },
        stdin=sp.DEVNULL,
        stdout=f,
        stderr=sp.STDOUT,
        user=uid,
        group=uid,
        extra_groups=[],
    )
    while proc.poll() is None:
        try:
            proc.wait(timeout=15)
        except sp.TimeoutExpired:
            tail = (results / "console.log").read_bytes()[-2048:].strip()
            if not b"===p1 shutdown===" in tail or not tail.endswith(b"reboot: Power down"):
                continue
            if (
                time.time() - max((d / f).stat().st_mtime for f in (name + ".out", "docker.xfs"))
                < 60
            ):
                continue
            if sp.run(["e2fsck", "-fn", name + ".out"], cwd=d, capture_output=True).returncode:
                continue
            proc.terminate()
            proc.wait(timeout=60)
print("QEMU exited", proc.returncode, flush=True)
if proc.returncode:
    raise SystemExit("VM failed")
with (results / "check-disk.log").open("xb") as f:
    cmd("e2fsck", "-fn", name + ".out", stdout=f, stderr=sp.STDOUT)
import hashlib
import shutil

export = d / ("export-" + name)
export.mkdir(mode=0o700)
os.chown(export, uid, uid)
with (results / "export.log").open("xb") as log:
    cmd(
        "debugfs",
        "-R",
        "rdump / " + export.name,
        name + ".out",
        user=uid,
        group=uid,
        extra_groups=[],
        env={"PATH": "/usr/sbin:/usr/bin:/bin"},
        stdout=log,
        stderr=sp.STDOUT,
    )
assert all(not f.is_symlink() and (f.is_file() or f.is_dir()) for f in export.rglob("*"))
shutil.copytree(export, results / "raw")
with (results / "RAW_SHA256SUMS").open("x") as f:
    for item in sorted(results.rglob("*")):
        if item.is_file() and item.name != "RAW_SHA256SUMS":
            print(
                hashlib.sha256(item.read_bytes()).hexdigest(),
                item.relative_to(results),
                sep="  ",
                file=f,
            )
log = (results / "console.log").read_text(errors="replace")
assert "DIAG_DONE" in log and "CHECK_RC=0" in log and "Power down" in log
print("EXPORTED")
