"""Exercise the real relay in both offline client namespaces. No provider requests."""

import asyncio
import json
import os
from pathlib import Path
from adapters import sandbox
from bridge_test import main
from platform_check import network_id, platform_id

data = json.loads(Path("/out/network.json").read_text())
assert __debug__ and data["target"] == platform_id()
os.environ.update(PATH="/clients:" + os.environ["PATH"], CLAUDE_BIN="/clients/claude")
channels = []


def command(index):
    channel, route = [("ssy", "CO55"), ("chatgpt", "XS61")][index % 2]
    ns = "/run/netns/" + channel
    assert data["cli"][channel]["rules"] == network_id(ns)
    channels.append(channel)
    return (
        ["nsenter", "--net=" + ns]
        + sandbox("/run/eda.sock", route)
        + ["--proc", "/proc", "/usr/bin/python3", "-I", "/relay.py"]
    )


asyncio.run(main(synthetic_relay=command))
assert channels == ["ssy", "chatgpt", "ssy", "chatgpt", "ssy"]
Path("/out/relay_namespaces.json").write_text(json.dumps(channels))
