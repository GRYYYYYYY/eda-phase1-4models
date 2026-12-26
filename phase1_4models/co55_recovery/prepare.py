import sys
from pathlib import Path

x, w, r = map(Path, sys.argv[1:])
s = (x / "fixture_vm.py").read_text()
s = (
    s[: s.index("files=[")]
    + """files=[(check,'/run-check.sh'),(out/'guest.py','/recovery.py'),(out/'checkpoint.py','/checkpoint.py'),
       (out/'gcd_guard.py','/gcd_guard.py'),(out/'B.point','/B.point'),(out/'B.json','/B.json'),(out/'probe.tcl','/probe.tcl')]
"""
    + s[s.index("for source,dest in files:") :]
)
(r / "vm.py").write_text(s)
for src in [Path("guest.py"), Path("checkpoint.py"), w / "overlay/gcd_guard.py"]:
    (r / src.name).write_bytes(src.read_bytes())
(r / "run-fixture.sh").write_text(
    (x / "run-fixture.sh").read_text().split("echo 'BEGIN fixture'")[0]
    + "cd /\npython3.12 -u /recovery.py\necho DIAG_DONE\n"
)
