import hashlib
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

d = Path(sys.argv[1])
pinned = Path(__file__).resolve().with_name("disks.sha256").read_text().splitlines()
orig = Path(os.environ["ORIG"])
p11 = orig / "evidence/p11"
p = Path(tempfile.mkdtemp(dir="/tmp", prefix="co55-check-p13a-"))
assert not (d / "scratch").exists()
(d / "scratch").write_text(str(p) + "\n")
for path in [
    next(p11.glob("docker2-vm-*/disks.sha256")),
    next(p11.glob("integration-*/boot.sha256")),
]:
    for line in path.read_text().splitlines():
        assert line in pinned
        digest, name = line.split()
        assert name in ("root.tar", "fs.tar", "bzImage", "bin.tar", "cache.tar")
        h = hashlib.sha256()
        with (path.parent / name).open("rb") as src, (p / name).open("xb") as dst:
            while buf := src.read(4 * 2**20):
                h.update(buf)
                dst.write(buf)
        assert h.hexdigest() == digest
        print(time.strftime("%T"), name, "verified")
        if name.endswith("tar") and name != "root.tar":
            subprocess.run(["tar", "-xf", name, "--no-same-owner"], check=True, cwd=p)
print(time.strftime("%T"), "staged")
