"""Guest-only. Restore a single bound B workpoint, with no host volume or raw dialog."""

import json
import re
import subprocess as sp
from pathlib import Path

from work_checkpoint import CAPTURE, RESTORE, atomic, digest, encode, unpack


def restore(out, slot):
    if slot["run_id"] != "p1v2-gcd-CO55-r1-B" or slot["route"] != "CO55":
        raise ValueError("B only")
    root = Path(__file__).resolve().parent
    src = json.loads((root / "source.json").read_bytes())
    ident = src["identity"]
    if (
        ident["run_id"] != slot["run_id"]
        or ident["input_sha256"] != slot["user_prompt_sha256"]
    ):
        raise ValueError("checkpoint identity")
    raw = (root / "source.point").read_bytes()
    progress, files = unpack(raw, ident, src["point_sha256"])
    if (
        progress["completed_tools"] != 28
        or progress["paid_posts"] != 28
        or progress["inflight_micro"]
        or len(files) != 9
        or {k: digest(v) for k, v in files.items()} != src["members"]
    ):
        raise ValueError("unverified B")
    iso = json.loads((out / "trial/isolation.json").read_bytes())
    cid = iso["container_id"]
    if not re.fullmatch("[a-f0-9]{64}", cid) or iso["network_mode"] != "none":
        raise ValueError("solver identity")

    def run(program, data=None):
        return sp.run(
            [
                "docker",
                "exec",
                "-i",
                "-u",
                "ic_atlas",
                "-w",
                "/app",
                cid,
                "/usr/bin/python3",
                "-I",
                "-c",
                program,
            ],
            input=data,
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
            timeout=90,
            check=True,
        ).stdout

    data = json.loads(raw)["files"]
    run(RESTORE, encode(data))
    captured = json.loads(run(CAPTURE))
    if any(captured.get(k) != v for k, v in data.items()):
        raise ValueError("restore readback")
    atomic(
        out / "restored.json",
        encode(
            dict(
                workpoint=src["point_sha256"],
                previous=ident["attempt"],
                restored=src["members"],
                official=False,
                source_only="B",
                training_use="evaluation_only",
            )
        ),
    )
