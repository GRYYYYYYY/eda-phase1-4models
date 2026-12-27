"""Host-only read of a bound ODB and SPEF. Only trusted Tcl and image SDC are executed."""

import hashlib
import io
import json
import re
import sys
import tarfile
import time
from pathlib import Path

from audit_fixture import lines
from evidence import parse
from runtime import HERE, fresh, load, ready, sha


def spef_payload(blob):
    # IEEE SPEF header. No other records, numeric fields or identifiers are stripped.
    rows = blob.splitlines(keepends=True)
    dates = [i for i, row in enumerate(rows) if row.startswith(b"*DATE ")]
    assert len(dates) == 1 and dates[0] < 16
    i = dates[0]
    assert re.fullmatch(rb'\*DATE +"[^"\r\n]+"\r?\n', rows[i])
    rows[i] = b'*DATE ""\n'
    return b"".join(rows)


def compatible_history(root, scope, chain, keys, files):
    odb, spef = keys
    origin = max(x["number"] for x in chain if x["changes"].get(odb) == files[odb])
    assert chain[origin - 1]["number"] == origin and spef in chain[origin - 1]["changes"]
    old = chain[origin - 1]["changes"][spef]
    changes = []
    for x in chain[origin:]:
        for k in [*x["changes"], *x["removed"]]:
            if k == spef:
                new = x["changes"][k]
                a, b = [root / "objects" / h for h in (old, new)]
                assert sha(a) == old and sha(b) == new
                assert spef_payload(a.read_bytes()) == spef_payload(b.read_bytes())
                changes.append(dict(number=x["number"], prior=old, updated=new))
                old = new
            else:
                assert not (
                    k.startswith("app/" if scope == "app/out/" else scope)
                    and k.endswith(
                        (
                            ".v",
                            ".sv",
                            ".vh",
                            ".svh",
                            ".tcl",
                            ".sdc",
                            ".constr",
                            ".odb",
                            ".spef",
                            ".def",
                        )
                    )
                )
    assert old == files[spef]
    return origin, changes


def main(state, label, annotate=False, scope="app/out/"):
    assert scope in ("app/out/", "tmp/opt/run70/")
    assert re.fullmatch("[A-Za-z0-9_-]+", label)
    t0 = time.time()
    img = ready(state)
    root = state.parent
    d = root / "history" / label
    doc = load(d / "manifest.json")
    assert sha(d / "work.point") == doc["point"] and (d / "post-sta.json").exists() == annotate
    chain = lines(d / "lineage.jsonl")
    assert doc["number"] == len(chain) and chain[-1]["point"] == doc["point"]
    f = doc["files"]
    keys = [scope + "6_final.odb", scope + "6_final.spef"]
    origin, header_changes = compatible_history(root, scope, chain, keys, f)
    blobs = {"check." + k.rsplit(".", 1)[1]: (root / "objects" / f[k]).read_bytes() for k in keys}
    spef = blobs["check.spef"]
    nets = len(re.findall(rb"(?m)^\*D_NET\s", spef))
    assert nets > 0 and b'*DESIGN "gcd"' in spef
    blobs.update(
        {
            "check.tcl": (HERE / "post_sta.tcl").read_bytes(),
            "orfs.sh": (HERE.parent / "native_gcd/flow/orfs.sh").read_bytes(),
        }
    )
    if annotate:
        prefix = blobs["check.tcl"].split(
            b"if {[llength [info commands report_parasitic_annotation]]}"
        )[0]
        blobs["check.tcl"] = (
            prefix
            + b"""report_parasitic_annotation -report_unannotated
puts "END_ANNOTATION"
foreach net [$block getNets] {
 if {[$net isSpecial]} {continue}
 set num [expr {[llength [$net getITerms]]+[llength [$net getBTerms]]}]
 if {$num<=1} {
  puts "SINGLE_ENDPOINT [$net getName] $num"
  foreach pin [$net getITerms] {puts "ENDPOINT [[$pin getInst] getName]/[[$pin getMTerm] getName]"}
  foreach pin [$net getBTerms] {puts "ENDPOINT [$pin getName]"}
 }
}
puts "POST_STA_DONE"
"""
        )
    archive = io.BytesIO()
    hashes = {}
    with tarfile.open(fileobj=archive, mode="w") as stream:
        for k, b in blobs.items():
            ent = tarfile.TarInfo(k)
            ent.uid = ent.gid = 2000
            ent.mode = 0o400
            ent.size = len(b)
            stream.addfile(ent, io.BytesIO(b))
            hashes["/tmp/" + k] = hashlib.sha256(b).hexdigest()
    assert [hashes["/tmp/check." + k.rsplit(".", 1)[1]] for k in keys] == [f[k] for k in keys]
    hashes["/etc/ic_atlas/measure.sdc"] = sha(state / "series/work/gcd/environment/measure.sdc")
    t1 = time.time()
    with fresh(img) as (_, run, security):
        t2 = time.time()
        run("tar", "--no-same-owner", "-xf", "-", "-C", "/tmp", data=archive.getvalue(), cwd="/")

        def verify():
            found = {
                k: v
                for v, k in [
                    row.split() for row in run("sha256sum", *hashes, cwd="/").decode().splitlines()
                ]
            }
            assert found == hashes

        verify()
        t3 = time.time()
        log = run("bash", "/tmp/orfs.sh", "tcl", "/tmp/check.tcl", cwd="/")
        t4 = time.time()
        verify()
    t5 = time.time()
    raw = d / ("post-sta-" + str(time.time_ns()) + ".log")
    raw.write_bytes(log)
    out = log.decode()
    assert "POST_STA_DONE" in out and "[ERROR" not in out and "Error:" not in out
    if annotate:
        audit = load(d / "post-sta.json")
        assert all(audit["hashes"][k] == v for k, v in hashes.items() if k != "/tmp/check.tcl")
        assert "END_ANNOTATION" in out
        with (d / "annotation.json").open("x") as fp:
            json.dump(
                dict(
                    number=doc["number"],
                    point=doc["point"],
                    tool_sha=hashes["/tmp/check.tcl"],
                    log_sha=sha(raw),
                    total_s=t5 - t0,
                ),
                fp,
            )
        print("ANNOTATION_VERIFIED")
        return
    observations = [r for r in out.splitlines() if r.startswith("worst slack ")]
    parse("sta", observations, {})
    n = int(re.findall(r"TCL_ODB_OK gcd (\d+)", out)[0])
    slack = {r.split()[2]: float(r.split()[3]) for r in observations}
    summary = dict(
        number=doc["number"],
        point=doc["point"],
        joint_write=origin,
        spef_date_only_changes=header_changes,
        scope=scope,
        hashes=hashes,
        instances=n,
        spef_nets=nets,
        log_sha256=sha(raw),
        observations=observations,
        slack_ns=slack,
        annotation=[a for a in out.splitlines() if "unannotated" in a or "not annotated" in a],
        warning_count=out.count("[WARNING"),
        official=False,
        clock="propagated",
        security=security,
        host_prepare_s=t1 - t0,
        container_s=t2 - t1,
        restore_s=t3 - t2,
        sta_s=t4 - t3,
        recheck_and_cleanup_s=t5 - t4,
        total_s=t5 - t0,
    )
    with (d / "post-sta.json").open("x") as fp:
        json.dump(summary, fp, indent=2)
    print("POST_STA_VERIFIED", n, nets, slack, summary["warning_count"])


if __name__ == "__main__":
    options = sys.argv[4:]
    assert options in ([], ["annotation"], ["run70"], ["run70", "annotation"])
    main(
        Path(sys.argv[1]),
        sys.argv[3],
        "annotation" in options,
        "tmp/opt/run70/" if "run70" in options else "app/out/",
    )
