"""Produce a separate B-only derivative. Do not modify acknowledged checkpoints."""

import json
import re
import sys
from pathlib import Path

from checkpoint import atomic, digest, encode, pack, unpack


def read(f):
    return json.loads(f.read_bytes())


def bundle(c, u):
    if not __debug__:
        raise RuntimeError("verification requires assertions")
    vm = c / "B"
    binding = read(vm / "binding.json")
    p = vm / "raw/attempts" / binding["attempt"]
    assert binding["mode"] == "B" and binding["start"]["official"] is False
    assert read(vm / "closed.json")["manifest"] == digest(
        (vm / "raw/manifest.json").read_bytes()
    )
    manifest = read(vm / "raw/manifest.json")
    for name in [
        "private-tools.jsonl",
        "public.jsonl",
        "restored.json",
        "start.json",
        "recovery/latest.json",
    ]:
        assert manifest[name] == digest((p / name).read_bytes())
    latest = read(p / "recovery/latest.json")
    row = read(vm / "boundary-11.json")
    assert (
        row["attempt"] == binding["attempt"]
        and row["point"] == latest["point"]
        and row["in_flight"] == 0
    )
    raw = (c / "extracted/work.point").read_bytes()
    assert raw == (c / "from-disk/work.point").read_bytes()
    ident = latest["identity"]
    assert (
        ident["attempt"] == binding["attempt"]
        and ident["run_id"] == "p1v2-gcd-CO55-r1-B"
    )
    progress, files = unpack(raw, ident, row["point"])
    assert (
        progress["completed_tools"] == 11
        and progress["tools_sha256"] == manifest["private-tools.jsonl"]
    )
    assert {k: digest(v) for k, v in files.items()} == read(p / "restored.json")[
        "restored"
    ]
    entries = list(
        map(json.loads, (p / "private-tools.jsonl").read_bytes().splitlines())
    )
    public = [
        r
        for r in map(json.loads, (p / "public.jsonl").read_bytes().splitlines())
        if r["type"] == "tool"
    ]
    assert len(entries) == 22 and len(public) == 11
    command = entries[18]["command"]
    assert (
        public[9]["command_sha256"] == digest(command.encode())
        and public[9]["exit"] == 0
    )
    extra = re.fullmatch(
        r"mkdir -p /app/model; cat > /app/model/cyc\.py <<'EOF'\n(.*?)^EOF\npython3 /app/model/cyc\.py\s*",
        command,
        re.S | re.M,
    )
    if not extra:
        raise ValueError("literal not recoverable")
    code = extra[1].encode()
    name = "model/cyc.py"
    files[name] = code
    assert (
        name not in read(p / "restored.json")["restored"] and not entries[19]["stderr"]
    )
    evidence = read(c / "independent.json")["exploration"]
    assert evidence["posts"] == 10 and evidence["local_stop"] == "slot_budget"
    assert not read(vm / "budget.json")["inflight_micro"]
    progress.update(
        reason="slot_budget",
        paid_posts=10,
        cumulative_posts=38,
        cumulative_tools=39,
        prior_checkpoint=row["point"],
        inflight_micro=0,
        derived_from_tool=10,
        inherited=read(p / "restored.json")["workpoint"],
        script_stdout_sha256=digest(entries[19]["stdout"].encode()),
    )
    output = pack(ident, progress, files)
    data = encode(
        dict(
            identity=ident,
            progress=progress,
            point_sha256=digest(output),
            members={k: digest(v) for k, v in files.items()},
        )
    )
    for path, body in [(u / "B.json", data), (u / "B.point", output)]:
        if path.exists():
            assert path.read_bytes() == body
        else:
            atomic(path, body)
    print("Bound artifacts", len(files), "additional literal bytes", len(code))


if __name__ == "__main__":
    bundle(*map(Path, sys.argv[1:]))
