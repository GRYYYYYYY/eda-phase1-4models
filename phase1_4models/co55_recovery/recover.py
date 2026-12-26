"""Extract only solver-provenanced files. Never replay shell commands on the host."""

import json
import re
import sys
from pathlib import Path

from checkpoint import atomic, digest, encode, pack

if not __debug__:
    raise RuntimeError("verification requires assertions")
base, dest = map(Path, sys.argv[1:])
pins = json.loads((base / "redo-files.json").read_bytes())
for arm in "AB":
    (trial,) = (base / "attempts").glob("*-" + arm + "-*")
    meta = base / arm

    def get(name):
        p = trial / name
        raw = p.read_bytes()
        if digest(raw) != pins[str(p.relative_to(base))]:
            raise ValueError("seal")
        return raw

    manifest = (meta / "raw/manifest.json").read_bytes()
    assert (
        digest(manifest) == json.loads((meta / "closed.json").read_bytes())["manifest"]
    )
    for name, sha in json.loads(manifest).items():
        assert digest(get(name)) == sha
    start = json.loads(get("start.json"))
    assert (
        start["run_id"] == "p1v2-gcd-CO55-r1-" + arm
        and start["attempt"] == trial.name
        and start["route"] == "CO55"
    )
    events = list(map(json.loads, get("private-tools.jsonl").splitlines()))
    public = [
        x
        for x in map(json.loads, get("public.jsonl").splitlines())
        if x["type"] == "tool"
    ]
    assert len(events) == 2 * len(public)
    for i, row in enumerate(public):
        assert digest(events[2 * i]["command"].encode()) == row["command_sha256"]
        assert events[2 * i + 1]["exit"] == row["exit"]
    budget = json.loads((meta / "budget.json").read_bytes())
    assert budget["inflight_micro"] == 0
    usage = json.loads((meta / "usage.json").read_bytes())
    assert len(usage) == len(list(trial.glob("post-*.json")))
    ident = {
        k: start[k]
        for k in [
            "run_id",
            "attempt",
            "input_sha256",
            "canonical_model",
            "commit",
            "effort",
            "route",
        ]
    }
    ident["image"] = json.loads(
        next((base / "cal/raw/trials").glob("gcd-noop-*/isolation.json")).read_bytes()
    )["actual_image_id"]
    ident["manifest_sha256"] = digest(manifest)
    progress = dict(
        completed_tools=len(public),
        paid_posts=len(usage),
        last_tool_elapsed=public[-1]["elapsed"],
        inflight_micro=0,
        guard_micro=budget["guard_micro"],
        tools_sha256=digest(get("private-tools.jsonl")),
        native_session=False,
        reason="client_failure" if arm == "A" else "slot_budget",
    )
    files = {}
    if arm == "B":
        assert json.loads(get("budget-stop.json")) == dict(
            reason="slot_budget", seq=29, inflight=0
        )
        prefix = "trial/verifier/artifacts/"
        index = {x["path"]: x for x in json.loads(get(prefix + "INDEX.json"))["files"]}
        for name in (
            "constraint.sdc",
            "flow/flow.tcl",
            "flow/synth.tcl",
            "src/gcd.v",
            "out/gcd_synth.v",
            "out/gcd_synth.json",
            "out/synth.log",
        ):
            key = (
                "graded_final/" + name[4:]
                if name.startswith("out/")
                else "delivered/" + name
            )
            data = get(prefix + key)
            assert (
                digest(data) == index[key]["sha256"]
                and len(data) == index[key]["bytes"]
            )
            files[name] = data

        def literal(i, path):
            cmd = events[2 * i - 2]["command"]
            return re.search(
                "cat > " + re.escape(path) + " <<'EOF'\n(.*?)^EOF(?:\n|$)",
                cmd,
                re.M | re.S,
            )[1].encode()

        assert literal(23, "/app/src/gcd.v") == files["src/gcd.v"]
        files["tb/tb_gcd.v"] = literal(13, "/app/tb/tb_gcd.v")
        files["flow/abc.constr"] = literal(17, "/app/flow/abc.constr")
        probe = literal(25, "/tmp/min.tcl")
        assert b'puts "DIE [database die_area]"' in probe
        atomic(dest / "probe.tcl", probe)
        progress["probe_sha256"] = digest(probe)
    raw = pack(ident, progress, files)
    if files:
        atomic(dest / (arm + ".point"), raw)
    atomic(
        dest / (arm + ".json"),
        encode(
            dict(
                identity=ident,
                progress=progress,
                members={k: digest(v) for k, v in files.items()},
                point_sha256=digest(raw) if files else None,
            )
        ),
    )
    print(arm, len(files), len(public), len(usage))
