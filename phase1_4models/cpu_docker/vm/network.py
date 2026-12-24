"""Guest-only no-egress checks, unrelated to a grant or provider receipt."""

import json
import os
import socket
import subprocess as sp
import tempfile
from pathlib import Path
from platform_check import network_id, private_proc, platform_id
from adapters import sandbox

assert __debug__ and not Path("/inspire").exists()
assert private_proc()
print("interfaces", socket.if_nameindex(), flush=True)
os.environ.update(PATH="/clients:" + os.environ["PATH"], CLAUDE_BIN="/clients/claude")
report = {"target": platform_id(), "connections_permitted": False, "cli": {}}


def run(*args, data=None):
    return sp.check_output(args, input=data, timeout=90, text=True).strip()


assert all(
    i == "lo"
    or (
        i.startswith("dummy")
        and (Path("/sys/class/net") / i / "operstate").read_text().strip() == "down"
    )
    for _, i in socket.if_nameindex()
)
with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as mock:
    sock = Path(tmp) / "eda.sock"
    mock.bind(str(sock))
    for channel, route, binary, ver in [
        ("ssy", "CO55", "claude", "2.1.355"),
        ("chatgpt", "XS61", "codex", "0.179.0"),
    ]:
        ns = "/run/netns/" + channel
        run("ip", "netns", "add", channel)
        enter = ["nsenter", "--net=" + ns]
        run(
            *enter,
            "nft",
            "-f",
            "-",
            data="table inet offline {\nchain output { type filter hook output priority 0; policy drop; }\n}\n",
        )
        print("NAMESPACE", channel, network_id(ns), flush=True)
        assert not run(*enter, "ip", "route", "show", "table", "all")
        args = enter + sandbox(sock, route) + ["--proc", "/proc"]
        # Check the real adapter mount list with a synthetic socket, no credential.
        code = """import os,socket
assert socket.if_nameindex()==[(1,'lo')]
assert os.path.exists('/proc/self/status') and os.path.exists('/run/eda.sock')
for p in ['/repo','/previous','/out','/inputs','/tests','/solution','/auth','/var/run/docker.sock','/run/docker.sock','/clients','/proc/1/root/repo','/home/client/.codex/auth.json']:
    assert not os.path.exists(p), p
print(os.readlink('/proc/self/ns/net'))"""
        identity = run(*args, "/usr/bin/python3", "-I", "-c", code)
        assert identity == run(*enter, "readlink", "/proc/self/ns/net")
        assert identity not in [r["netns"] for r in report["cli"].values()]
        value = run(*args, "/" + binary, "--version")
        assert ver in value.split()
        report["cli"][channel] = dict(version=ver, netns=identity, rules=network_id(ns))
        print("OFFLINE_CLIENT_PASS", binary, ver, identity, flush=True)
Path("/out/network.json").write_text(json.dumps(report, indent=2))
