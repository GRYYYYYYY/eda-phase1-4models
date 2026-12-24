"""Only allow fixed read-only metadata requests from the isolated SSY client."""

import json
import os
from pathlib import Path
import secrets
import select
import socket
import subprocess
import tty
import time
from adapters import sandbox
from platform_check import network_id, platform_id, calibration_ok

CODE = """
import socket,sys,json,os
assert socket.if_nameindex()==[(1,'lo')]
assert not any(os.path.exists(x) for x in ('/auth','/dev/ttyS1','/repo','/previous','/out','/run/docker.sock','/home/client/.codex/auth.json'))
with socket.socket(socket.AF_UNIX) as c:
    c.connect('/run/eda.sock')
    c.sendall(sys.argv[1].encode()+b'\\n')
    print(json.dumps(json.loads(c.makefile('rb').readline(1024))))
"""


def exchange(fd, op):
    os.write(fd, op + b"\n")
    buf = bytearray()
    end = time.monotonic() + 32
    while len(buf) < 1024 and time.monotonic() < end:
        if not select.select([fd], [], [], 2)[0]:
            continue
        buf.extend(os.read(fd, 512))
        if buf.endswith(b"\n"):
            return json.loads(buf)
    raise RuntimeError("no valid metadata reply")


def main():
    assert __debug__ and not Path("/inspire").exists()
    data = json.loads(Path("/out/network.json").read_text())
    assert data["target"] == platform_id() and calibration_ok()
    os.environ.update(
        PATH="/clients:" + os.environ["PATH"], CLAUDE_BIN="/clients/claude"
    )
    path = "/run/metadata-" + secrets.token_hex(8) + ".sock"
    fd = os.open("/dev/ttyS1", os.O_RDWR | os.O_NOCTTY)
    tty.setraw(fd)
    record = []
    with socket.socket(socket.AF_UNIX) as srv:
        srv.bind(path)
        srv.settimeout(45)
        srv.listen(1)
        for channel, route, op in [
            ("chatgpt", "XS61", "CATALOG"),
            ("ssy", "CO55", "POST"),
            ("ssy", "CO55", "OTHER_HOST"),
            ("ssy", "CO55", "CATALOG"),
            ("ssy", "CO55", "CATALOG"),
            ("ssy", "CO55", "NOAUTH"),
        ]:
            ns = "/run/netns/" + channel
            assert network_id(ns) == data["cli"][channel]["rules"]
            args = (
                ["nsenter", "--net=" + ns]
                + sandbox(path, route)
                + ["--proc", "/proc", "/usr/bin/python3", "-I", "-c", CODE, op]
            )
            p = subprocess.Popen(args, stdout=subprocess.PIPE)
            try:
                with srv.accept()[0] as conn:
                    conn.settimeout(15)
                    raw = conn.makefile("rb").readline(64)
                    assert raw == op.encode() + b"\n"
                    if channel == "chatgpt":
                        response = {"denied": "channel"}
                    else:
                        response = exchange(fd, raw[:-1])
                    conn.sendall(json.dumps(response).encode() + b"\n")
                result = json.loads(p.communicate(timeout=30)[0])
                assert p.returncode == 0 and result == response
                record.append(dict(channel=channel, operation=op, reply=result))
                print(
                    "METADATA_CHECK",
                    channel,
                    op,
                    result.get("denied", result.get("status")),
                    flush=True,
                )
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
    os.write(fd, b"END\n")
    os.close(fd)
    os.unlink(path)
    Path("/out/metadata.json").write_text(json.dumps(record, indent=2))
    assert [x["reply"].get("denied") for x in record] == [
        "channel",
        "policy",
        "policy",
        None,
        "duplicate",
        None,
    ]
    assert record[3]["reply"]["status"] == 200 and len(record[3]["reply"]["ids"]) == 2
    assert record[5]["reply"]["status"] == 401
    print("METADATA_ONLY_PASS")


if __name__ == "__main__":
    main()
