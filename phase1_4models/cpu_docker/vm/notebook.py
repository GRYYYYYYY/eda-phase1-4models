"""One explicit offline step on the verified docker2 notebook. Never submit a job."""

import argparse
import json
from pathlib import Path
import subprocess as sp
import sys

if not __debug__:
    raise SystemExit("Assertions required")
p = argparse.ArgumentParser()
p.add_argument("folder", type=Path)
p.add_argument("step", choices=["stage", "bridge", "metadata", "gcd", "status"])
a = p.parse_args()
v = a.folder.resolve(strict=True)
here = Path(__file__).resolve().parent
name = a.step
assert (v / "boot.sha256").is_file()
assert (v / "remote/probe.py").is_file()
if name == "stage":
    assert not list(v.glob("qz-*.json"))
    sp.run([sys.executable, "-B", str(v / "remote/p11_qz.py")], check=True)
node = json.loads(next(v.glob("qz-*.json")).read_text())["docker2"]
assert (
    node["gpu_count"] == 0
    and node["image"] == "verl-ppo-async-cu132:2.3"
    and node["status"] == "RUNNING"
)
if name == "status":
    for log in sorted(v.glob("*.console")):
        print(
            log.stem,
            log.read_text().splitlines()[-1][:100]
            if log.stat().st_size
            else "starting",
        )
        file = v / log.stem / "console.log"
        if file.is_file():
            for line in file.read_text(errors="replace").splitlines()[-4:]:
                print(line[:160])
    sys.exit()
if name == "metadata":
    assert "EXPORTED" in (v / "gcd1.console").read_text()
    assert (v / "trusted.crt").is_file() and (v / "metadata_host.py").is_file()
    assert (v / "metadata_host.py").read_bytes() == (
        here / "metadata_host.py"
    ).read_bytes()
if name != "stage":
    assert "STAGED" in (v / "stage.console").read_text()
    name += "1"
    src = "boot"
else:
    src = "stage"
with (v / (name + ".py")).open("xb") as dst:
    dst.write((here / (src + ".py")).read_bytes())
cell = v / (name + ".cell")
with cell.open("x") as f:
    f.write(f"""from pathlib import Path
import subprocess as sp
s=Path({str(v)!r})
with (s/'{name}.console').open('xb') as log:
 p=sp.Popen(['/usr/bin/python3','-Bu','{name}.py'],cwd=s,stdin=sp.DEVNULL,stdout=log,stderr=sp.STDOUT,env=dict(LANG='C.UTF-8',HOME='/tmp',PATH='/usr/sbin:/usr/bin:/sbin:/bin'),start_new_session=True)
print('started',p.pid)
""")
with (v / (name + ".receipt")).open("xb") as receipt:
    sp.run(
        [sys.executable, "-B", str(v / "remote/probe.py"), "docker2", str(cell)],
        stdout=receipt,
        check=True,
    )
s = (v / (name + ".receipt")).read_text()
assert "started " in s and "release temporary kernel 204" in s, (
    "Check original attempt before any further action"
)
print("Started verification step", name, "on docker2")
