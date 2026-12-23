import asyncio, hashlib, json, os, shutil, time, subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IDS = {
    "CF52": "anthropic/claude-fable-5.2",
    "CO55": "anthropic/claude-opus-5.5",
    "XS61": "gpt-6.1-sol",
    "XA63": "gpt-6.3-astra",
}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def claude(model):
    assert model in (IDS["CF52"], IDS["CO55"])
    return [
        "/claude",
        "--bare",
        "--print",
        "--model",
        model,
        "--effort",
        "high",
        "--no-session-persistence",
        "--verbose",
        "--output-format",
        "stream-json",
        "--permission-mode",
        "dontAsk",
        "--tools",
        "",
        "--strict-mcp-config",
        "--mcp-config",
        json.dumps(
            {
                "mcpServers": {
                    "eda": {"command": "/usr/bin/python3", "args": ["-I", "/relay.py"]}
                }
            }
        ),
        "--allowedTools",
        "mcp__eda__run",
    ]


def codex(model):
    assert model in (IDS["XS61"], IDS["XA63"])
    opts = [
        'model_reasoning_effort="high"',
        'web_search="disabled"',
        "features.apps=false",
        "features.plugins=false",
        "features.multi_agent=false",
        "features.multi_agent_v2=false",
        "features.shell_tool=false",
        "features.memories=false",
        "features.js_repl=false",
        "features.shell_snapshot=false",
        'mcp_servers.eda.command="/usr/bin/python3"',
        'mcp_servers.eda.args=["-I","/relay.py"]',
        "mcp_servers.eda.required=true",
        'mcp_servers.eda.default_tools_approval_mode="approve"',
        "mcp_servers.eda.tool_timeout_sec=57600",
        'approval_policy="never"',
    ]
    return (
        [
            "/codex",
            "exec",
            "-m",
            model,
            "--ignore-user-config",
            "--ignore-rules",
            "--skip-git-repo-check",
            "--no-subagents",
            "--ephemeral",
            "--json",
            "-s",
            "read-only",
        ]
        + [s for x in opts for s in ["-c", x]]
        + ["-"]
    )


def sandbox(sock, route):
    c = route.startswith("C")
    cli = (
        Path(os.environ.get("CLAUDE_BIN") or shutil.which("claude"))
        if c
        else Path(shutil.which("codex"))
    ).resolve()
    return [
        "bwrap",
        "--unshare-all",
        "--share-net",
        "--new-session",
        "--die-with-parent",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "lib",
        "--symlink",
        "usr/lib64",
        "lib64",
        "--symlink",
        "usr/bin",
        "bin",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--tmpfs",
        "/home",
        "--dir",
        "/home/client",
        "--dir",
        "/home/client/.codex",
        "--tmpfs",
        "/work",
        "--setenv",
        "PWD",
        "/work",
        "--chdir",
        "/work",
        "--ro-bind",
        str(cli),
        "/claude" if c else "/codex",
        "--ro-bind",
        str(ROOT / "relay.py"),
        "/relay.py",
        "--ro-bind",
        str(sock),
        "/run/eda.sock",
        "--setenv",
        "HOME",
        "/home/client",
        "--setenv",
        "CODEX_HOME",
        "/home/client/.codex",
        "--setenv",
        "PATH",
        "/usr/bin:/bin",
        "--setenv",
        "LANG",
        "C.UTF-8",
    ]


def offline_run(path, command, limit=4):
    args = [
        "bwrap",
        "--unshare-all",
        "--new-session",
        "--die-with-parent",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "lib",
        "--symlink",
        "usr/lib64",
        "lib64",
        "--symlink",
        "usr/bin",
        "bin",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--bind",
        str(path),
        "/app",
        "--chdir",
        "/app",
        "--setenv",
        "PATH",
        "/usr/bin:/bin",
        "/bin/bash",
        "-c",
        command,
    ]
    try:
        p = subprocess.run(args, capture_output=True, timeout=limit, text=True)
        return dict(exit=p.returncode, stdout=p.stdout, stderr=p.stderr)
    except subprocess.TimeoutExpired:
        return dict(exit=124, timeout=True)


class Bridge:
    def __init__(self, execute, log):
        self.execute = execute
        self.log = log
        self.guard = asyncio.Lock()
        self.start = time.monotonic()

    async def call(self, r, w):
        try:
            x = json.loads(await asyncio.wait_for(r.readline(), 5))
            if (
                set(x) != {"command"}
                or not isinstance(x["command"], str)
                or "\x00" in x["command"]
            ):
                return
            async with self.guard:
                result = await self.execute(x["command"])
                body = json.dumps(result, ensure_ascii=False).encode()
                event = dict(
                    type="tool",
                    elapsed=time.monotonic() - self.start,
                    command_sha256=sha(x["command"].encode()),
                    result_sha256=sha(body),
                    exit=result["exit"],
                    training_use="evaluation_only",
                )
                self.log(event)
                w.write(body + b"\n")
                await w.drain()
        finally:
            w.close()
