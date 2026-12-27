"""Verify a data-only snapshot, then read databases in a disposable offline container."""

import hashlib
import io
import json
import re
import secrets
import sys
import tarfile
import time
from pathlib import Path

from evidence import parse
from runtime import HERE, fresh, identity, load, ready, setup_bundle, sha


def main(state, label):
    assert re.fullmatch("[a-zA-Z0-9_-]+", label)
    start = time.time()
    img = ready(state)
    setup_bundle(state)
    from work_checkpoint import atomic, encode, unpack

    t = state.parent
    dest = t / "history" / label
    doc = load(dest / "manifest.json")
    files = doc["files"]
    raw = (dest / "work.point").read_bytes()
    ident = json.loads(raw)["identity"]
    assert ident["context"] == identity.EXPECTED and ident["run_id"] == "p1v2-gcd-CO55-r1-B"
    progress, app = unpack(raw, ident, doc["point"])
    assert progress["completed_tools"] == doc["number"]
    assert {f"app/{k}": hashlib.sha256(v).hexdigest() for k, v in app.items()} == {
        k: v for k, v in files.items() if k.startswith("app/")
    }
    assert doc["temp_index"] == progress["outcome"]["temporary"]
    idx = t / "objects" / doc["temp_index"]
    assert sha(idx) == doc["temp_index"] and {k: v[1] for k, v in load(idx)["index"].items()} == {
        k: v for k, v in files.items() if k.startswith("tmp/")
    }
    diag = "tmp/p13b-reader-" + secrets.token_hex(6)
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:

        def add(name, data):
            assert (
                re.fullmatch("(app|tmp)/[A-Za-z0-9_.\\/-]+", name) and ".." not in Path(name).parts
            )
            item = tarfile.TarInfo(name)
            item.size = len(data)
            item.mode = 0o600
            item.uid = item.gid = 2000
            tar.addfile(item, io.BytesIO(data))

        for name, h in sorted(files.items()):
            assert re.fullmatch("[0-9a-f]{64}", h)
            data = (t / "objects" / h).read_bytes()
            assert hashlib.sha256(data).hexdigest() == h
            add(name, data)
        for name in ["orfs.sh", "odb.tcl", "odb.py"]:
            add(diag + "/" + name, (HERE.parent / "native_gcd/flow" / name).read_bytes())
        # Temporary objects can include deliberate zero-instance controls.
        # Never qualify these objects as a submitted GCD database.
        add(
            diag + "/inspect.tcl",
            b"""read_db $::env(PROBE_ODB)
set b [ord::get_db_block]
puts "TCL_ODB_OK [$b getName] [llength [$b getInsts]]"
""",
        )
        add(
            diag + "/inspect.py",
            b"""import os, odb, openroad
tech=openroad.Tech()
design=openroad.Design(tech)
design.readDb(os.environ['PROBE_ODB'])
b=design.getBlock()
print('PY_ODB_OK',b.getName(),len(b.getInsts()))
""",
        )
        add(
            diag + "/layout.py",
            b'import os,pya\nx=pya.Layout()\nx.read(os.environ["PROBE_GDS"])\nassert x.top_cell().name=="gcd" and not x.top_cell().bbox().empty()\nprint("READ_LAYOUT",x.top_cell().name,x.cells())\n',
        )
    before = time.time()
    results = []
    with fresh(img) as (cid, run, security):
        t0 = time.time()
        run("tar", "--no-same-owner", "-xf", "-", "-C", "/", data=archive.getvalue(), cwd="/")

        def rehash():
            prog = """import sys,json,os,hashlib,pathlib
assert os.getuid()==2000
for name,h in json.load(sys.stdin).items():
 p=pathlib.Path('/')/name
 assert p.resolve()==p and p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==h
"""
            run("/usr/bin/python3", "-I", "-c", prog, data=encode(files), cwd="/")

        rehash()
        t1 = time.time()
        for name, h in sorted(files.items()):
            if not name.endswith((".odb", ".gds")):
                continue
            record = dict(path=name, sha256=h, scope=name.split("/")[0], point=doc["point"])
            read_at = time.time()
            if name.endswith(".odb"):
                records = {}
                for mode, f in [("tcl", "odb.tcl"), ("python", "odb.py")]:
                    diagnostic = record["scope"] == "tmp"
                    if diagnostic:
                        f = f.replace("odb.", "inspect.")
                    log = run(
                        "env",
                        "PROBE_ODB=/" + name,
                        "/bin/bash",
                        "/" + diag + "/orfs.sh",
                        mode,
                        "/" + diag + "/" + f,
                        cwd="/",
                    ).decode()
                    obs = [s for s in log.splitlines() if s.startswith(("TCL_ODB_OK", "PY_ODB_OK"))]
                    assert len(obs) == 1
                    tool, top, n = obs[0].split()
                    assert top and int(n) >= 0
                    assert diagnostic or (top == "gcd" and int(n) > 0)
                    if mode == "tcl":
                        record.update(instances=int(n), top=top)
                    actual = run("sha256sum", "/" + name).decode().split()
                    assert actual == [h, "/" + name]
                    assert (record["top"], record["instances"]) == (top, int(n))
                    if not int(n) or top != "gcd":
                        assert diagnostic
                        record["classification"] = "excluded_non_design"
                        records[mode] = obs
                        continue
                    record["classification"] = "temporary_only" if diagnostic else "app_database"
                    parse(
                        "tcl_odb" if mode == "tcl" else "python_odb",
                        obs,
                        dict(record, actual_path=actual[1].lstrip("/"), read_sha256=actual[0]),
                    )
                    records[mode] = obs
                record.update(observations=records)
            else:
                out = run(
                    "env",
                    "PROBE_GDS=/" + name,
                    "bash",
                    "/" + diag + "/orfs.sh",
                    "klayout",
                    "-b",
                    "-r",
                    "/" + diag + "/layout.py",
                    cwd="/",
                ).decode()
                top, cells = re.findall("READ_LAYOUT (\\S+) (\\d+)", out)[0]
                record.update(top=top, cells=int(cells))
            record["wall_s"] = time.time() - read_at
            results.append(record)
            print("READ", name, h[:10], record.get("instances", record.get("cells")), flush=True)
        rehash()
        assert any(x["scope"] == "app" and "instances" in x for x in results)
        t2 = time.time()
    receipt = dict(
        point=doc["point"],
        number=doc["number"],
        parent=doc["parent"],
        checked_members=len(files),
        files_unchanged=True,
        objects=results,
        security=security,
        host_prepare_s=before - start,
        container_s=t0 - before,
        restore_s=t1 - t0,
        tools_s=t2 - t1,
        cleanup_s=time.time() - t2,
        total_s=time.time() - start,
    )
    assert not (dest / "readback.json").exists()
    atomic(dest / "readback.json", encode(receipt))
    print("READBACK_VERIFIED", doc["number"], len(results))


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[3])
