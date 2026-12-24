"""Offline guest ONLY. Two scripted protocols, real CLI, relay and isolated Docker."""

import asyncio
import http.server
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import traceback
from unittest.mock import patch

import live
import manage
import mock_cli
from platform_check import calibration_ok, network_id, platform_id

DEST = Path("/out/local-fixture")
ORIGINAL = live.launch_cmd


def server(channel):
    name = "fixture_" + channel
    ns = "/run/netns/" + name
    subprocess.run(["ip", "netns", "add", name], check=True)
    with open("/proc/thread-self/ns/net") as old, open(ns) as new:
        try:
            os.setns(new.fileno(), 0)
            assert socket.if_nameindex() == [(1, "lo")]
            subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
            subprocess.run(
                ["nft", "-f", "-"],
                check=True,
                text=True,
                input='table inet fixture {\nchain output { type filter hook output priority 0; policy drop; oifname "lo" accept; }\n}\n',
            )
            assert not subprocess.check_output(["ip", "route", "show", "default"])
            httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), mock_cli.Fake)
        finally:
            os.setns(old.fileno(), 0)
    return ns, httpd


def exercise(route, ns, fake):
    out = DEST / route
    out.mkdir()
    nonce = secrets.token_hex(24)
    fake.trace = []
    fake.command = "sha256sum /app/challenge | cut -c1-64 | tee /app/answer"
    fake.expected = manage.plan.sha(nonce.encode())
    fake.reply = "fixture " + fake.expected
    base = "http://127.0.0.1:" + str(fake.server_port)
    manage.save(
        out / "limits.json",
        dict(mode="LOCAL_FIXTURE", target=platform_id(), network=network_id(ns)),
    )

    def launch(key, sock, net, final):
        assert net == ns and key == route
        args = ORIGINAL(key, sock, net, final)
        i = args.index("/usr/bin/python3")
        # Keep production mounts, CLI flags, MCP config and private proc. Replace
        # only credential bootstrap/provider with the isolated loopback fixture.
        client = args[i + 3 :]
        if key.startswith("C"):
            flags = {
                "ANTHROPIC_BASE_URL": base,
                "ANTHROPIC_API_KEY": "dummy",
                "ENABLE_TOOL_SEARCH": "0",
                "DISABLE_AUTOUPDATER": "1",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            }
        else:
            flags = {"CODEX_API_KEY": "dummy", "OPENAI_BASE_URL": base + "/v1"}
            client[-1:-1] = [
                "-c",
                'model_provider="fixture"',
                "-c",
                'model_providers.fixture={name="Fixture",base_url="'
                + base
                + '/v1",wire_api="responses",env_key="CODEX_API_KEY",request_max_retries=0,stream_max_retries=0}',
            ]
        return (
            args[:i]
            + [x for k, v in flags.items() for x in ("--setenv", k, v)]
            + client
        )

    passed = False
    print("LOCAL_START", route, flush=True)
    try:
        with patch.object(live, "launch_cmd", launch):
            match = asyncio.run(
                manage.probe(route, manage.PROBE_PROMPT, out, ns, nonce)
            )
        passed = bool(
            match
            and len(fake.trace) == 2
            and fake.trace[1]["tool_return"]
            and all(
                r["model"] == live.IDS[route]
                and r["effort"] == "high"
                and r["exact_prompt"]
                for r in fake.trace
            )
        )
    except Exception:
        traceback.print_exc()
    manage.save(
        out / "fixture.json",
        dict(route=route, mode="LOCAL_FIXTURE", passed=passed, requests=fake.trace),
    )
    print("LOCAL_RESULT", route, passed, len(fake.trace), flush=True)
    return passed


if __name__ == "__main__":
    assert __debug__ and not Path("/inspire").exists() and calibration_ok()
    net = json.loads(Path("/out/network.json").read_text())
    assert net["target"] == platform_id() and net["connections_permitted"] is False
    DEST.mkdir()
    home = Path("/tmp/empty-auth")
    home.mkdir()
    (home / "auth.json").write_text("{}")
    os.environ.update(
        PATH="/clients:" + os.environ["PATH"],
        CLAUDE_BIN="/clients/claude",
        CODEX_HOME=str(home),
        SSY_AUTH_FILE=str(home / "auth.json"),
    )
    mock_cli.PROMPT = manage.PROBE_PROMPT
    pairs = {ch: server(ch) for ch in ("ssy", "chatgpt")}
    for _, fake in pairs.values():
        threading.Thread(target=fake.serve_forever, daemon=True).start()
    try:
        assert all(
            [
                exercise(key, *pairs[manage.channel(key)])
                for key in ("CO55", "XS61", "CF52", "XA63")
            ]
        )
    finally:
        for _, fake in pairs.values():
            fake.shutdown()
            fake.server_close()
    print("LOCAL_FIXTURE_COMPLETE")
