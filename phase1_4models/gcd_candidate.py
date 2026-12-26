"""Stage a candidate GCD task and transport overlays. Never launch a paid trial."""

import argparse
import json
from pathlib import Path
import shutil

import gcd_guard
import tool_watch

ROOT = Path(__file__).resolve().parent


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError("Recheck frozen source before applying GCD integration")
    return text.replace(old, new)


def stage(dest):
    dest = Path(dest)
    dest.mkdir(mode=0o700)
    guest = dest / "guest"
    tool_watch.stage(guest)
    pair = ROOT / "evidence/p12/pair"
    task = ROOT / "atlas/tasks/spec2gds/digital/gcd"
    change = gcd_guard.stage_environment(task / "environment", dest / "environment")
    for name in ["gate_control.py", "gcd_guard.py"]:
        shutil.copyfile(ROOT / name, guest / name)
    live = guest / "live.py"
    text = replace(
        live.read_text(),
        "async def session(route, body, execute, out, ns):",
        """import gate_control
from gcd_guard import require_inputs

async def session(route, body, execute, out, ns):
    return await gate_control.supervise(
        lambda: _client_session(route, body, execute, out, ns), out)

async def _client_session(route, body, execute, out, ns):""",
    )
    text = replace(
        text,
        "                    e = parse(x)",
        """                    e = parse(x)
                    if gate_control.read_stop(out) is not None:
                        if e and e.get("model") and e["model"] not in (
                            IDS[route], plan.ROUTES[route][2], "<synthetic>"):
                            raise RuntimeError("unexpected model")
                        raise gate_control.RelayStop()""",
    )
    text = replace(
        text,
        "                if await p.wait():",
        """                code = await p.wait()
                if gate_control.read_stop(out) is not None:
                    raise gate_control.RelayStop()
                if code:""",
    )
    text = replace(
        text,
        '            raise RuntimeError("live task isolation check")',
        """            raise RuntimeError("live task isolation check")
        await require_inputs(environment, self.slot)""",
    )
    live.write_text(text)
    # The broker sets the flag on the first *pre-send* budget refusal only.
    broker = (pair / "pair_broker.py").read_text()
    broker = replace(
        broker,
        "            w.send(legacy.refusal())\n            continue\n        o=json.loads(data)",
        """            from gate_control import refusal
            reply=legacy.refusal()
            if not (ledger/f"post-{count}.json").exists():
                reply=refusal(reply,reason,count,meter.account.inflight)
            w.send(reply)
            continue
        o=json.loads(data)""",
    )
    host = dest / "host"
    host.mkdir()
    (host / "pair_broker.py").write_text(broker)
    shutil.copyfile(ROOT / "gate_control.py", host / "gate_control.py")
    handler = replace(
        (pair / "guest.py").read_text(),
        "        result = wire.exchange(req)",
        """        result = wire.exchange(req)
        from gate_control import receive
        receive(p,nrequests,result)""",
    )
    handler = replace(
        handler, 'P1_PAIR_TRACE="1"', 'P1_PAIR_TRACE="1",P1_GUEST_ALERTS="1"'
    )
    (guest / "guest.py").write_text(handler)
    for path in dest.glob("*/*.py"):
        compile(path.read_bytes(), str(path), "exec")
    manifest = dict(
        change=change,
        scope="offline_candidate",
        activated=False,
        files={
            str(f.relative_to(dest)): gcd_guard.sha(f)
            for f in sorted(dest.rglob("*"))
            if f.is_file()
        },
    )
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    stage(parser.parse_args().stage)
