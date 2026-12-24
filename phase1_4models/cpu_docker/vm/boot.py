"""No NIC, shared filesystem or monitor. Optional SSY metadata-only test."""

from pathlib import Path as P
import fcntl
import os
import subprocess as sp
import pwd
import shutil
import time
import re
import hashlib
import json
import platform
import sys
import resource

os.umask(0o077)
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
if not __debug__:
    raise RuntimeError("Assertions required")
node = json.loads(next(P().glob("qz-*.json")).read_text())["docker2"]
assert hashlib.sha256(platform.node().encode()).hexdigest() == node["pod_sha256"]
assert node["image"] == "verl-ppo-async-cu132:2.3" and node["gpu_count"] == 0
d = P(P("scratch").read_text().strip())
assert d.resolve() == d and d.parent == P("/tmp") and d.name.startswith("p11vm-")
key = P(sys.argv[0]).stem
assert re.fullmatch("(bridge|gcd|smoke|metadata)[0-9]+", key)
mode = key.rstrip("0123456789")
metadata_only = mode == "metadata"
if metadata_only:
    mode = "bridge"
out = P(key)
out.mkdir()
lock = open("active.lock", "a")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
u = pwd.getpwnam("ubuntu")


def run(argv, *, launch=False, **kw):
    op = sp.Popen if launch else sp.run
    return op(
        argv,
        cwd=d,
        user=u.pw_uid,
        group=u.pw_gid,
        extra_groups=[],
        env=dict(
            PATH="/bin:/usr/bin",
            HOME=str(d),
            LANG="C",
            QEMU_MODULE_DIR=str(d / "fs"),
            MKE2FS_CONFIG=str(d / "fs/mke2fs.conf"),
        ),
        **kw,
    )


print(time.ctime(), key, "uid", u.pw_uid, flush=True)
for name in ["root.tar", "bzImage", "fs.tar"]:
    shutil.copyfile(name, d / name)
    os.chown(d / name, u.pw_uid, u.pw_gid)
for line in P("boot.sha256").read_text().splitlines():
    digest, k = line.split()
    with (d / k).open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == digest
run(["tar", "xf", "root.tar"], check=True)
run(["tar", "xf", "fs.tar"], check=True)
fs = ["fs/loader", "--library-path", "fs/lib"]
run(["truncate", "-s", "6G", key + ".out"], check=True)
run(fs + ["fs/mke2fs", "-t", "ext4", "-m0", "-F", "-q", key + ".out"], check=True)
cmd = [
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
    "root=/dev/vda rw rootwait init=/boot.sh panic=1 console=ttyS0,115200 loglevel=5 tsc=unstable clocksource=hpet mode="
    + mode
    + " overlay.redirect_dir="
    + ("0" if mode == "bridge" else "1"),
]
for i, path in enumerate(["root.new", key + ".out", "docker.xfs", "inputs.ext4"]):
    cmd.extend(
        [
            "-drive",
            "if=none,format=raw,id=d%d,file=%s" % (i, path)
            + (",readonly=on" if i == 3 else ""),
            "-device",
            "virtio-blk-pci,drive=d%d" % i,
        ]
    )
if mode == "bridge" and (d / "gcd1.out").is_file():
    # The completed calibration disk is a read-only verifier input, never a bind
    # mount into the solve container or the bwrap client.
    assert "EXPORTED" in P("gcd1.console").read_text()
    cmd.extend(
        [
            "-drive",
            "if=none,format=raw,id=prev,readonly=on,file=gcd1.out",
            "-device",
            "virtio-blk-pci,drive=prev",
        ]
    )
if metadata_only:
    # The only host operations available are two unauthenticated GETs.
    # No arbitrary network forwarding. No secrets in broker or VM.
    endpoint = key + ".sock"
    for name in ("metadata_host.py", "trusted.crt"):
        target = d / (key + "." + name)
        with target.open("xb") as f:
            f.write(P(name).read_bytes())
        os.chown(target, u.pw_uid, u.pw_gid)
    cmd.extend(["-serial", "unix:" + endpoint])
    with (out / "metadata-host.jsonl").open("xb") as f:
        broker = run(
            [
                "/usr/bin/python3",
                "-I",
                "-u",
                key + ".metadata_host.py",
                endpoint,
                key + ".trusted.crt",
                hashlib.sha256(P("trusted.crt").read_bytes()).hexdigest(),
            ],
            launch=True,
            stdout=f,
            stderr=sp.STDOUT,
        )
    for _ in range(100):
        if (d / endpoint).is_socket() or broker.poll() is not None:
            break
        time.sleep(0.1)
    assert broker.poll() is None and (d / endpoint).is_socket()
print(" ".join(cmd))
disk = d / (key + ".out")
console = out / "console.log"
with console.open("xb") as log:
    proc = run(cmd, launch=True, stdout=log, stderr=sp.STDOUT)
    print("emulator pid", proc.pid, flush=True)
    while proc.poll() is None:
        try:
            proc.wait(timeout=20)
        except sp.TimeoutExpired:
            # Some emulated ACPI shutdowns park the final vCPU after Linux
            # unmounts the disks. Only signal our own child after shutdown.
            tail = console.read_bytes()[-2048:].strip()
            if (
                not tail.endswith(b"reboot: Power down")
                or b"===p1 shutdown===" not in tail
            ):
                continue
            if any(
                time.time() - f.stat().st_mtime < 60 for f in (disk, d / "docker.xfs")
            ):
                continue
            if run(
                fs + ["fs/e2fsck", "-fn", str(disk)], capture_output=True, timeout=30
            ).returncode:
                continue
            print(
                "clean output disk after kernel shutdown, closing emulator", flush=True
            )
            proc.terminate()
            proc.wait(timeout=60)
print("vm exited", proc.returncode, time.ctime())
if metadata_only:
    if broker.poll() is None:
        broker.terminate()
    print("metadata host exit", broker.wait(timeout=15))
with (out / "export.log").open("xb") as log:
    run(fs + ["fs/e2fsck", "-fn", str(disk)], stdout=log, stderr=sp.STDOUT, check=True)
    run(["mkdir", key], check=True)
    run(
        fs + ["fs/debugfs", "-R", "rdump / " + key, str(disk)],
        stdout=log,
        stderr=sp.STDOUT,
        check=True,
    )
assert not any(p.is_symlink() for p in (d / key).rglob("*"))
shutil.copytree(d / key, out / "raw", symlinks=True)
with (out / "RAW_SHA256SUMS").open("x") as manifest:
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.name != "RAW_SHA256SUMS":
            with p.open("rb") as f:
                print(
                    hashlib.file_digest(f, "sha256").hexdigest(),
                    p.relative_to(out),
                    sep="  ",
                    file=manifest,
                )
print("EXPORTED", time.ctime())
