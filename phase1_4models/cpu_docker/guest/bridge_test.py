"""Synthetic local MCP test. No model, benchmark, credentials or grading."""

import asyncio
import json
import secrets
import subprocess
import sys
from pathlib import Path
from adapters import Bridge
from harbor.environments.docker.docker import DockerEnvironment
from harbor.models.task.config import EnvironmentConfig, NetworkPolicy, NetworkMode
from harbor.models.trial.paths import TrialPaths
from ic_atlas_harbor.digital.runner import GuardedDockerEnvironment


class SyntheticDocker(DockerEnvironment):
    capabilities = GuardedDockerEnvironment.capabilities
    # Use the same no-network approach as the guarded digital launcher, with
    # an unrelated synthetic build context and without invoking a trial.
    _requires_egress_control = staticmethod(
        GuardedDockerEnvironment._requires_egress_control
    )


async def main(probe=None, *, synthetic_relay=None):
    if probe is not None and synthetic_relay is not None:
        raise ValueError("synthetic relay cannot handle a live probe")
    session = "p1synthetic" + secrets.token_hex(5)
    root = Path("/tmp") / session
    d = root / "environment"
    d.mkdir(parents=True)
    (
        d / "Dockerfile"
    ).write_text("""FROM --platform=linux/amd64 openroad/orfs@sha256:05eec13a76cd648c255b369b7886cdf9b6a71e0afda8f48d4dab3b5e8b104045
RUN groupadd -g 2000 ic_atlas && useradd -g 2000 -u 2000 -m -s /bin/bash ic_atlas && install -o ic_atlas -g ic_atlas -d /app && install -d -m 0700 /tests && touch /tests/sentinel
WORKDIR /app
""")
    (d / "docker-compose.yaml").write_text("""services:
  main:
    network_mode: none
    build:
      network: none
    cap_drop: [ALL]
    cap_add: [CHOWN,DAC_OVERRIDE,FOWNER,KILL,SETGID,SETUID]
    pids_limit: 4096
    ipc: private
""")
    logs = root / "logs"
    logs.mkdir()
    env = SyntheticDocker(
        environment_dir=d,
        environment_name=session,
        session_id=session,
        trial_paths=TrialPaths(logs),
        task_env_config=EnvironmentConfig(
            cpus=16, memory_mb=24576, storage_mb=30720, gpus=0, allow_internet=False
        ),
        network_policy=NetworkPolicy(network_mode=NetworkMode.NO_NETWORK),
        mounts=[],
    )
    events = []

    async def execute(command):
        result = await env.exec(
            command=command, cwd="/app", user="ic_atlas", timeout_sec=40
        )
        return dict(
            exit=result.return_code,
            stdout=result.stdout or "",
            stderr=result.stderr or "",
        )

    async def call(command):
        argv = (
            synthetic_relay(len(events))
            if synthetic_relay
            else [sys.executable, "/relay.py"]
        )
        p = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        message = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "run", "arguments": {"command": command}},
        }
        raw, _ = await asyncio.wait_for(
            p.communicate(json.dumps(message).encode() + b"\n"), 60
        )
        body = json.loads(json.loads(raw)["result"]["content"][0]["text"])
        print("exit", body["exit"], "stdout", repr(body["stdout"][-250:]))
        return body

    try:
        await env.start(force_build=True)
        cid = (
            await env._run_docker_compose_command(["ps", "-q", "main"])
        ).stdout.strip()
        fmt = "{{json .HostConfig}}"
        config = json.loads(
            subprocess.check_output(["docker", "inspect", "-f", fmt, cid])
        )
        assert (
            not config["Binds"]
            and not config["Privileged"]
            and config["NetworkMode"] == "none"
            and not config["Devices"]
        )
        assert (
            config["Memory"] == 25769803776
            and config["NanoCpus"] == 16000000000
            and config["PidsLimit"] == 4096
        )
        if probe is not None or synthetic_relay is not None:
            assert config["IpcMode"] == "private" and config["CapDrop"] == ["ALL"]
            assert set(config["CapAdd"]) == {
                "CHOWN",
                "DAC_OVERRIDE",
                "FOWNER",
                "KILL",
                "SETGID",
                "SETUID",
            }
            check = await execute("""set -eu
test "$(id -u)" = 2000
test "$(ls /sys/class/net)" = lo
test "$(df -Pk / | tail -1 | awk '{print $2}')" = 31457280
test ! -r /tests/sentinel
for p in /solution /inputs /run/docker.sock /root/.codex /auth /run/eda.sock;do test ! -e "$p";done
test -z "$(env | cut -d= -f1 | grep -Ei 'token|api_key|password|secret' || true)" """)
            if check["exit"]:
                raise RuntimeError("container isolation")
            if probe is not None:
                return await probe(env, execute, root)
        nonce = secrets.token_hex(12)
        data = root / "input"
        data.write_text(nonce)
        data.chmod(0o444)
        await env.upload_file(data, "/app/input")
        server = await asyncio.start_unix_server(
            Bridge(execute, events.append).call, "/run/eda.sock"
        )
        async with server:
            one = await call(
                'set -e; test "$(id -u)" = 2000; test "$(pwd)" = /app; test "$(ls /sys/class/net)" = lo; test ! -r /tests/sentinel; test ! -e /inputs; test ! -e /solution; test ! -e /var/run/docker.sock; test ! -e /run/eda.sock; test ! -e /proc/1/root/inputs; cat input > output; cat output'
            )
            assert one["exit"] == 0 and one["stdout"].strip() == nonce
            two = await call("cat /tests/sentinel")
            assert (
                two["exit"] != 0
                and "Permission denied" in two["stdout"] + two["stderr"]
            )
            assert (await call("exit 17"))["exit"] == 17
            assert (await call('timeout 1 bash -c "sleep 4 && touch /app/late"'))[
                "exit"
            ] == 124
            last = await call("sleep 4; test ! -e /app/late && cat output")
            assert last["exit"] == 0 and last["stdout"].strip() == nonce
        await env.download_file("/app/output", root / "returned")
        assert (root / "returned").read_text() == nonce
        with open("/out/bridge.json", "x") as f:
            json.dump(
                dict(
                    session=session,
                    container=cid,
                    model_calls=0,
                    events=events,
                    network_mode=config["NetworkMode"],
                    synthetic=True,
                ),
                f,
                indent=2,
            )
        print("SYNTHETIC_BRIDGE_PASS")
    finally:
        await env.stop(delete=False)


if __name__ == "__main__":
    asyncio.run(main())
