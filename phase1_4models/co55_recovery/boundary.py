"""Wait at the tool return boundary. Only a live client can be released."""

import asyncio
import base64
import json
import shlex
import time

from work_checkpoint import CAPTURE, atomic, digest, encode, pack, unpack


def save(out, identity, progress, files):
    raw = pack(identity, progress, files)
    sha = digest(raw)
    path = out / (sha + ".point")
    atomic(path, raw)
    unpack(path.read_bytes(), identity, sha)
    index = out / "latest.json"
    previous = json.loads(index.read_bytes()) if index.exists() else {}
    if previous and previous["identity"] != identity:
        raise ValueError("different trial")
    state = dict(
        point=sha, identity=identity, progress=progress, previous=previous.get("point")
    )
    atomic(index, encode(state))
    older = previous.get("previous")
    if (
        older
        and older not in [sha, state["previous"]]
        and len(older) == 64
        and older.isalnum()
    ):
        (out / (older + ".point")).unlink(missing_ok=True)
    return sha


async def checkpoint(env, p, start, n):
    directory = p / "recovery"
    directory.mkdir(exist_ok=True, mode=0o700)
    try:
        meta = json.loads((p / "start.json").read_bytes())
        identity = {
            key: meta[key]
            for key in (
                "run_id",
                "route",
                "attempt",
                "input_sha256",
                "canonical_model",
                "effort",
                "commit",
            )
        }
        if identity["attempt"] != p.name or identity["route"] != "CO55":
            raise ValueError("trial")
        isolation = json.loads((p / "trial/isolation.json").read_bytes())
        identity.update(
            image=isolation["actual_image_id"], context=isolation["context_sha256"]
        )
        cmd = shlex.join(["/usr/bin/python3", "-I", "-c", CAPTURE])
        remaining = max(1, int(57600 - (time.monotonic() - start)))
        result = await env.exec(
            command=cmd, cwd="/app", user="ic_atlas", timeout_sec=remaining
        )
        if result.return_code:
            raise RuntimeError("capture")
        files = {
            k: base64.b64decode(v, validate=True)
            for k, v in json.loads(result.stdout).items()
        }
        if "constraint.sdc" not in files:
            raise ValueError("incomplete capture")
        progress = dict(
            completed_tools=n,
            elapsed=time.monotonic() - start,
            native_session=False,
            tools_sha256=digest((p / "private-tools.jsonl").read_bytes()),
        )
        sha = save(directory, identity, progress, files)
    except Exception as e:
        # Preserve previous snapshot and alert, never discard the actual tool result.
        sha = None
        atomic(directory / ("error-%d.json" % n), encode(dict(error=type(e).__name__)))
    marker = directory / "pending.json"
    atomic(marker, encode(dict(op="boundary", attempt=p.name, tool=n, point=sha)))
    while marker.exists():
        await asyncio.sleep(0.2)


def runner(sp, wire, lock, p, *args, **kwargs):
    marker = p / "recovery/pending.json"
    with sp.Popen(*args, **kwargs) as proc:
        try:
            while proc.poll() is None:
                if marker.exists():
                    with lock:
                        reply = wire.exchange(json.loads(marker.read_bytes()))
                    if reply == {"wait": False}:
                        marker.unlink()
                    elif reply == {"wait": True}:
                        time.sleep(2)
                    else:
                        raise ValueError("invalid checkpoint ack")
                time.sleep(0.25)
            return proc
        except BaseException:
            if proc.poll() is None:
                proc.terminate()
            raise
