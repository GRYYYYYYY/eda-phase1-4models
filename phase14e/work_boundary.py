"""Offline recovery commits using an injected snapshot reader. Only an acknowledged, live boundary can release a tool."""

import asyncio
import base64
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import zlib

from .work_checkpoint import atomic, digest, encode, pack, unpack
from .phase14e_lifecycle import Stopped, exists, fence, remaining


def _read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing or linked backup")
    return path.read_bytes()


def _install_index(index, data, previous, end, cache):
    # fsync all bulk work outside the fence. latest.json is the only commit
    # record. A prepared *.point or temporary/N.json is never sufficient.
    out = index.parent.parent
    with tempfile.NamedTemporaryFile(dir=index.parent, delete=False) as staged:
        path = Path(staged.name)
        try:
            staged.write(data)
            staged.flush()
            os.fsync(staged.fileno())
            if _read(path) != data:
                raise ValueError("index readback")
            with fence(out):
                remaining(out, end)
                if (_read(index) if exists(index) else None) != previous:
                    raise ValueError("concurrent commit")
                active = json.loads(_read(out / "tool-active.json"))
                progress = json.loads(data)["progress"]
                if (
                    progress["tool_key"] != active["tool"]
                    or progress["outcome"]["command_hash"] != active["command"]
                ):
                    raise ValueError("different active tool")
                # Derived compatibility cache may lead by one on crash. Readers
                # use the immutable numbered manifest bound into latest.json.
                cache_path = index.parent / "temporary/latest.json"
                old_cache = _read(cache_path) if exists(cache_path) else None
                atomic(cache_path, cache)
                try:
                    remaining(out, end)
                    os.replace(path, index)
                except BaseException:
                    # Restore the compatibility cache on ordinary failure.
                    # After a process crash _previous_tmp still uses the root.
                    if old_cache is None:
                        cache_path.unlink(missing_ok=True)
                    else:
                        atomic(cache_path, old_cache)
                    raise
                fd = os.open(index.parent, os.O_DIRECTORY | os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        finally:
            path.unlink(missing_ok=True)


def save(out, identity, progress, files, *, end=None, cache=None):
    index = out / "latest.json"
    prior = _read(index) if exists(index) else None
    previous = json.loads(prior) if prior is not None else {}
    if prior is not None:
        if previous["identity"] != identity:
            raise ValueError("different trial")
        if progress["completed_tools"] <= previous["progress"]["completed_tools"]:
            raise ValueError("stale checkpoint")
    raw = pack(identity, progress, files)
    sha = digest(raw)
    path = out / (sha + ".point")
    atomic(path, raw)
    unpack(_read(path), identity, sha)
    state = dict(
        point=sha, identity=identity, progress=progress, previous=previous.get("point")
    )
    if end is None and not exists(out.parent / "solve-clock.json"):
        # Preserve the standalone snapshot helper for offline callers.
        atomic(index, encode(state))
    else:
        if cache is None or digest(cache) != progress["outcome"]["temporary"]:
            raise ValueError("missing manifest")
        _install_index(index, encode(state), prior, end, cache)
    older = previous.get("previous")
    if (
        older
        and older not in [sha, state["previous"]]
        and re.fullmatch("[0-9a-f]{64}", older)
    ):
        (out / (older + ".point")).unlink(missing_ok=True)
    return sha


async def _capture(env, p, command, end):
    with fence(p):
        left = remaining(p, end)
    try:
        return await asyncio.wait_for(
            env.snapshot(*command, timeout_sec=math.ceil(left)),
            timeout=left,
        )
    except asyncio.TimeoutError:
        remaining(p, end)
        raise


def _previous_tmp(p, directory):
    root = directory / "latest.json"
    if exists(root):
        progress = json.loads(_read(root))["progress"]
        raw = _read(directory / "temporary" / ("%d.json" % progress["completed_tools"]))
        if digest(raw) != progress["outcome"]["temporary"]:
            raise ValueError("corrupt manifest")
        return json.loads(raw)["index"]
    old = json.loads(_read(p / "restored.json"))["temporary"]
    return {k: [None, v] for k, v in old.items()}


async def capture_tmp(env, p, directory, n, timeout, *, end=None):
    temp = directory / "temporary"
    temp.mkdir(mode=0o700, exist_ok=True)
    if temp.is_symlink():
        raise ValueError("linked recovery")
    if end is None:
        end = time.monotonic() + timeout
    prior = base64.b64encode(
        zlib.compress(encode(_previous_tmp(p, directory)), 6)
    ).decode()
    if len(prior) > 110000:
        prior = base64.b64encode(zlib.compress(b"{}")).decode()
    cmd = ("temporary", prior)
    result = await _capture(env, p, cmd, end)
    remaining(p, end)
    if result.return_code:
        raise RuntimeError("temporary_capture")
    record = json.loads(result.stdout)
    if record["skipped"] != []:
        raise ValueError("incomplete temporary capture")
    for key, raw in record.pop("changed").items():
        data = base64.b64decode(raw, validate=True)
        if digest(data) != key:
            raise ValueError("temporary_digest")
        path = temp / key
        if not exists(path):
            atomic(path, data)
    # Validate unchanged, restored and newly written blobs alike.
    for _, key in record["index"].values():
        if not re.fullmatch("[0-9a-f]{64}", key) or digest(_read(temp / key)) != key:
            raise ValueError("temporary_persistence")
    record.update(tool=n, training_use="evaluation_only")
    blob = encode(record)
    manifest = temp / ("%d.json" % n)
    atomic(manifest, blob)
    if _read(manifest) != blob:
        raise ValueError("temporary readback")
    return digest(blob), {k: v[1] for k, v in record["index"].items()}, 0


def status(command, rc, stdout, stderr):
    text = stderr + "\n" + stdout
    names = (
        "iverilog",
        "yosys",
        "vvp",
        "openroad",
        "python3",
        "klayout",
        "ic_atlas_checkpoint",
        "gds",
        "route",
        "sta",
        "sleep",
    )
    signals = {
        "import_error": r"ModuleNotFoundError|ImportError:",
        "missing_file": r"No such file or directory",
        "not_found": r"command not found",
        "permission": r"Permission denied",
        "python_error": r"Traceback \(most recent call last\)",
        "eda_error": r"\[ERROR [A-Z]{2,6}-\d+\]",
        "timeout": r"(?i)timed? ?out|timeout expired",
        "simulation_pass": r"ALL TESTS PASSED",
        "timing_violated": r"slack \(VIOLATED\)",
        "timing_met": r"slack \(MET\)",
        "killed": r"Killed|OOMKilled",
    }
    flags = sorted(k for k, v in signals.items() if re.search(v, text))
    kinds = [x for x in names if x in command.lower()]
    errors = [
        v
        for v in flags
        if v not in ("simulation_pass", "timing_met", "timing_violated")
    ]
    key = digest(encode([rc, kinds, errors or digest(command.encode())]))
    return dict(
        exit=rc,
        kinds=kinds,
        signals=flags,
        command_hash=digest(command.encode()),
        failure_key=key,
        result_hash=digest(text.encode()),
    )


async def _pause(p, end, delay):
    until = time.monotonic() + delay
    while True:
        left = remaining(p, end)
        wait = until - time.monotonic()
        if wait <= 0:
            return
        await asyncio.sleep(min(0.2, left, wait))


async def checkpoint(env, p, start, n, command, rc, stdout, stderr, limit):
    end = start + limit
    directory = p / "recovery"
    state = status(command, rc, stdout, stderr)
    with fence(p):
        remaining(p, end)
        active = json.loads(_read(p / "tool-active.json"))
        if state["command_hash"] != active["command"]:
            raise ValueError("unrelated tool")
        directory.mkdir(exist_ok=True, mode=0o700)
        if directory.is_symlink():
            raise ValueError("linked recovery")
        if not directory.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH):
            raise PermissionError("read-only recovery")
        marker = directory / "pending.json"
        if exists(marker):
            raise ValueError("pending reconciliation")
        index = directory / "latest.json"
        if (
            exists(index)
            and json.loads(_read(index))["progress"]["completed_tools"] >= n
        ):
            raise ValueError("stale checkpoint")
        meta = json.loads(_read(p / "start.json"))
        if digest(encode(meta)) != active["identity"]:
            raise ValueError("different start")
        keys = (
            "run_id",
            "route",
            "attempt",
            "input_sha256",
            "canonical_model",
            "effort",
            "commit",
        )
        identity = {k: meta[k] for k in keys}
        if identity["attempt"] != p.name or identity["route"] != "CO55":
            raise ValueError("trial")
        isolation = json.loads(_read(p / "trial/isolation.json"))
        identity.update(
            image=isolation["actual_image_id"], context=isolation["context_sha256"]
        )

    retries = 0
    while True:
        sha = None
        try:
            cmd = ("files", None)
            result = await _capture(env, p, cmd, end)
            remaining(p, end)
            if result.return_code:
                raise RuntimeError("capture")
            files = {
                k: base64.b64decode(v, validate=True)
                for k, v in json.loads(result.stdout).items()
            }
            if "constraint.sdc" not in files:
                raise ValueError("incomplete capture")
            tmpsha, tmp, skipped = await capture_tmp(
                env, p, directory, n, remaining(p, end), end=end
            )
            suffixes = (".log", ".rpt", ".txt")
            useful = {
                k: digest(v) for k, v in files.items() if not k.endswith(suffixes)
            }
            useful.update({k: v for k, v in tmp.items() if not k.endswith(suffixes)})
            state.update(
                temporary=tmpsha,
                skipped=skipped,
                design=digest(encode(useful)),
                members=len(files),
                temp_count=len(tmp),
                retried=retries,
                odb=sum(k.endswith(".odb") for k in files),
                gds=sum(k.endswith(".gds") for k in files),
            )
            progress = dict(
                completed_tools=n,
                elapsed=time.monotonic() - start,
                native_session=True,
                tool_key=active["tool"],
                tools_sha256=digest(_read(p / "private-tools.jsonl")),
                outcome=state,
            )
            cache = _read(directory / "temporary" / ("%d.json" % n))
            remaining(p, end)
            sha = save(directory, identity, progress, files, end=end, cache=cache)
        except Stopped:
            raise
        except Exception as exc:
            remaining(p, end)
            retries += 1
            atomic(
                directory / ("error-%d-%d.json" % (n, retries)),
                encode(dict(error=type(exc).__name__)),
            )
            # Fail closed on indeterminate publish (e.g. fsync failure after
            # rename). Never overwrite a possibly committed numbered manifest.
            index = directory / "latest.json"
            if (
                exists(index)
                and json.loads(_read(index))["progress"]["completed_tools"] >= n
            ):
                raise
        with fence(p):
            if json.loads(_read(p / "tool-active.json")) != active or exists(marker):
                raise ValueError("boundary conflict")
            remaining(p, end)
            atomic(
                marker,
                encode(
                    dict(
                        op="boundary", attempt=p.name, tool=n, point=sha, outcome=state
                    )
                ),
            )
        while exists(marker):
            await _pause(p, end, 0.2)
        remaining(p, end)
        if sha:
            return
        # Retry only the read-only capture while live, never the tool.
        await _pause(p, end, min(30, 2 ** min(retries, 5)))
