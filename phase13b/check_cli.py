"""Sandbox preflight without a model prompt."""

import os
import socket
import subprocess as sp
import sys
import tempfile
from pathlib import Path

state = Path(sys.argv[1])
bundle = state.parent / "bundle"
base = bundle / "phase1_4models"
sys.path.insert(0, str(base))
import adapters

os.environ["CLAUDE_BIN"] = str(bundle / "bin/claude")
os.environ["PATH"] = str(bundle / "bin") + ":" + os.environ["PATH"]
print("tools", sp.check_output(["bwrap", "--version"], text=True))
sp.run(["ldd", str(bundle / "bin/bwrap")], check=True)
with tempfile.TemporaryDirectory(dir="/tmp") as f:
    path = Path(f) / "test.sock"
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(path))
        cmd = [
            "unshare",
            "--net",
            "--",
            *adapters.sandbox(path, "CO55"),
            "--proc",
            "/proc",
            "/usr/bin/python3",
            "-I",
            "-c",
            "import os,socket,subprocess;assert [s for i,s in socket.if_nameindex()]==['lo'] and not os.path.exists('/inspire') and not os.path.exists('/run/docker.sock');subprocess.run(['/claude','--version'],check=True)",
        ]
        sp.run(cmd, check=True, timeout=30)
print("independent sandbox verified")
