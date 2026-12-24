"""Prepare private offline disks on the CPU notebook."""

import os
import subprocess as sp
import shutil
import tempfile
import pwd
import json
import hashlib
import platform
from pathlib import Path as P

os.umask(0o077)
node = json.loads(next(P().glob("qz-*.json")).read_text())["docker2"]
assert hashlib.sha256(platform.node().encode()).hexdigest() == node["pod_sha256"]
assert (
    node["gpu_count"] == 0
    and node["image"] == "verl-ppo-async-cu132:2.3"
    and node["cpu_count"] == 20
)
print("host", node["pod_sha256"], shutil.disk_usage("/tmp").free)
assert shutil.disk_usage("/tmp").free > 28 * 2**30
u = pwd.getpwnam("ubuntu")
assert u.pw_uid == 1000
d = P(tempfile.mkdtemp(prefix="p11vm-"))
with open("scratch", "x") as f:
    print(d, file=f)
for name in ["cache.tar", "bin.tar"]:
    src = d / name
    shutil.copyfile(name, src)
    print("copied", name)
sp.run(["sha256sum", "-c", str(P("disks.sha256").resolve())], cwd=d, check=True)
for name in ["cache.tar", "bin.tar"]:
    sp.run(["tar", "xf", name], cwd=d, check=True)
    (d / name).unlink()
sp.run(["chown", "-R", "ubuntu:ubuntu", str(d)], check=True)
print("STAGED")
