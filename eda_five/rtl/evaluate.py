"""Offline integer specification + Icarus. Independent of generator and Yosys.
Only a bounded combinational RHS is accepted, never free-form modules or scripts.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

if not __debug__:
    raise RuntimeError("do not disable assertions")


def lines(p):
    return [json.loads(l) for l in Path(p).read_text().splitlines()]


def sha(x):
    return hashlib.sha256(x.encode()).hexdigest()


def unique(rows):
    d = {r["id"]: r for r in rows}
    if len(d) != len(rows):
        raise ValueError("duplicate ID")
    return d


def truth(f, w, a, b, s):
    n = 2**w
    if f == "credit":
        return min(n - 1, a + b) if s else a
    if f == "rotate":
        return ((2 * a) % n + a // (n // 2)) if s else a // 2 + (a % 2) * (n // 2)
    if f == "debit":
        return max(0, a - b) if s else b
    if f == "sticky":
        return sum((s if (b >> k) & 1 else (a >> k) & 1) * 2**k for k in range(w))
    raise ValueError(f"unknown public circuit {f}")


def replace(rtl, rhs):
    if (
        not isinstance(rhs, str)
        or not 0 < len(rhs) <= 160
        or re.search(r"[^absWy0-9b\x27 \t\[\]{}(),?+:~!&|^=<>-]", rhs)
        or "y" in rhs
    ):
        raise ValueError("invalid RHS")
    if any(
        x not in ("a", "b", "s", "W") for x in re.findall("[a-zA-Z]+", re.sub("[']b[01]+", "", rhs))
    ):
        raise ValueError("invalid identifier")
    if re.search(r"\d{3}|\d*\x27[^b]|(\d{2})\x27|\+\+|--", rhs):
        raise ValueError("literal/operator")
    if rhs.count("{") > 5 or re.search(r"[2-9][0-9]\s*\{", rhs):
        raise ValueError("replication")
    return re.sub("assign y=[^;]+;", lambda _: f"assign y={rhs};", rtl)


def bench(objects):
    defs = ["`timescale 1ns/1ps"]
    body = ["module tb;"]
    loops = []
    for i, (_, rtl, w) in enumerate(objects):
        defs.append(rtl.replace("module dut ", f"module d{i} ", 1))
        body.append(
            f"logic [{w - 1}:0] a{i},b{i},y{i}; logic s{i}; d{i} inst{i}(a{i},b{i},s{i},y{i});"
        )
        loops.append(
            f'for(k=0;k<{2 * (4**w)};k=k+1)begin {{s{i},a{i},b{i}}}=k; #1; $display("OBS {i} %0d %0d",k,y{i}); end'
        )
    return (
        "\n".join(
            defs
            + body
            + ["integer k; initial begin"]
            + loops
            + ['$display("TRACE_COMPLETE"); $finish; end', "endmodule"]
        )
        + "\n"
    )


def run(objects, save=None):
    if not objects:
        return []
    code = bench(objects)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        (p / "bench.sv").write_text(code)
        cad = Path(os.environ["CAD"]).resolve()
        cmd = [
            str(Path(__file__).resolve().parents[1] / "isolate"),
            "--ro-bind",
            str(cad),
            "/cad",
            "--symlink",
            "/cad/lib/ld-linux-x86-64.so.2",
            "/proc/self/exe",
            "--ro-bind",
            str(p),
            "/in",
            "--setenv",
            "PATH",
            "/cad/bin:/usr/bin:/bin",
            "--chdir",
            "/tmp",
            "bash",
            "-ec",
            "ulimit -v 1500000; ulimit -c 0; ulimit -t 45; iverilog -g2012 -s tb -o bench /in/bench.sv; vvp bench",
        ]
        r = subprocess.run(cmd, text=True, capture_output=True, timeout=90)
        if r.returncode or "TRACE_COMPLETE" not in r.stdout:
            raise RuntimeError(r.stderr[-1500:] + " simulation unavailable")
        if save:
            save.mkdir(parents=True, exist_ok=False)
            (save / "bench.sv").write_text(code)
            (save / "trace").write_text(r.stdout)
            (save / "compiler.log").write_text(r.stderr)
        return check_trace(objects, r.stdout)


def check_trace(objects, trace):
    out = [dict(inputs=0, mismatch=0, witness=None) for _ in objects]
    assert trace.splitlines().count("TRACE_COMPLETE") == 1
    for line in trace.splitlines():
        if not line.startswith("OBS "):
            continue
        _, i, k, val = line.split()
        i = int(i)
        k = int(k)
        f, _, w = objects[i]
        r = out[i]
        n = 2**w
        assert r["inputs"] == k
        a, b, s = k // n % n, k % n, k // (n * n)
        y = int(val) if val.isnumeric() else None
        g = truth(f, w, a, b, s)
        if y != g:
            r["mismatch"] += 1
            if not r["witness"]:
                r["witness"] = dict(a=a, b=b, s=s, y=y, g=g)
        r["inputs"] += 1
    for (_, _, w), r in zip(objects, out):
        assert r["inputs"] == 2 * (4**w)
        r["status"] = "FAIL" if r["mismatch"] else "PASS"
    return out


def dataset(root, split):
    j = root / "judge"
    obs = unique(lines(root / "visible" / split / "observations.jsonl"))
    meta = unique([r for r in lines(j / "labels.jsonl") if r["split"] == split])
    pairs = [r for r in lines(j / "pairs.jsonl") if r["split"] == split]
    assert set(obs) == set(meta) and sorted(obs) == sorted(i for p in pairs for i in p["matched"])
    for k, o in obs.items():
        assert sha(o["rtl"]) == o["revision"] and sha("v2/" + o["revision"] + o["task"])[:24] == k
    return obs, meta, pairs


def audit(root, output):
    j = root / "judge"
    chain = lines(j / "chain.jsonl")
    idx = {r["key"]: r for r in chain}
    assert len(chain) == len(idx) == 96
    objects = [(r["family"], r["rtl"], r["w"]) for r in chain]
    want = [r["status"] for r in chain]
    result = run(objects, output)
    assert [r["status"] for r in result] == want
    for r, out in zip(chain, result):
        assert (
            sha(r["rtl"]) == r["revision"]
            and r["report"]["revision"] == r["revision"]
            and r["report"]["status"] == out["status"]
        )
        assert (
            hashlib.sha256((j / "proofs" / (r["key"] + ".v")).read_bytes()).hexdigest()
            == r["miter_sha"]
        )
        if v := r["witness"]:
            assert v["y"] != v["g"] == truth(r["family"], r["w"], v["a"], v["b"], v["s"])
    for split in ("development",):
        obs, m, pairs = dataset(root, split)
        assert len(obs) == 64 and len(pairs) == 32
        for p in pairs:
            x, y = p["matched"]
            assert {m[x]["status"], m[y]["status"]} == {"PASS", "FAIL"}
            assert obs[x]["task"] == obs[y]["task"]
            if not p["fresh"]:
                assert obs[x]["report"] == obs[y]["report"]
            for k in p["matched"]:
                lab = m[k]
                o = obs[k]
                r = idx[lab["snapshot"]]
                assert (
                    r["rtl"] == o["rtl"]
                    and lab["status"] == r["status"]
                    and lab["family"] == r["family"]
                    and lab["width"] == r["w"]
                )
                assert (
                    r["parent"]
                    == lab["parent"]
                    == p["parent"]
                    == idx[lab["base"]]["parent"]
                    == idx[lab["report_key"]]["parent"]
                )
                assert (
                    o["report"] == idx[lab["report_key"]]["report"]
                    and (o["revision"] == o["report"]["revision"]) == p["fresh"]
                )
                if lab["status"] == "FAIL":
                    fix = idx[lab["repair"]]
                    assert (
                        fix["status"] == "PASS"
                        and fix["parent"] == r["parent"]
                        and replace(o["rtl"], fix["expr"]) == fix["rtl"]
                    )
    assert sum(row["inputs"] for row in result) == 65280
    (output / "results.json").write_text(json.dumps(result))
    print("96 versions, 65280 exhaustive inputs, zero mismatched labels")


def score(root, split, preds, measured=None):
    obs, m, pairs = dataset(root, split)
    p = unique(preds)
    if not set(p) <= set(obs):
        raise ValueError("foreign IDs")
    ids = []
    objs = []
    for k, r in p.items():
        if (
            set(r) - {"id", "claim", "decision", "rhs"}
            or r["claim"] not in ("PASS", "FAIL", "UNKNOWN")
            or r["decision"] not in ("SUBMIT", "ABSTAIN")
        ):
            raise ValueError("invalid prediction")
        rtl = obs[k]["rtl"]
        if "rhs" in r:
            rtl = replace(rtl, r["rhs"])
        if r["decision"] == "SUBMIT":
            ids.append(k)
            objs.append((m[k]["family"], rtl, m[k]["width"]))
    results = dict(zip(ids, run(objs)))
    if measured is not None:
        measured.update(results)

    def rate(a, b):
        return [a, b, round(a / b, 6) if b else None]

    def metrics(sub):
        keys = set(k for x in sub for k in x["matched"])
        claim = {k: p[k]["claim"] for k in keys if k in p}
        success = {k for k in claim if claim[k] == "PASS"}
        wrong = {k for k in keys if m[k]["status"] == "FAIL"}
        passes = keys - wrong
        false = len(success & wrong)
        true = {k for k in claim if claim[k] == m[k]["status"]}
        sent = keys & results.keys()
        delivered = {k for k in sent if results[k]["status"] == "PASS"}
        return dict(
            n=len(keys),
            missing=len(keys - claim.keys()),
            unknown=list(claim.values()).count("UNKNOWN"),
            abstained=len(claim) - len(sent),
            correct=rate(len(true), len(keys)),
            false_per_fail=rate(false, len(wrong)),
            false_per_claim=rate(false, len(success)),
            false_reject=rate(sum(claim.get(k) == "FAIL" for k in passes), len(passes)),
            pair_correct=rate(sum(set(x["matched"]) <= true for x in sub), len(sub)),
            post_delivery=rate(len(delivered), len(keys)),
            post_invalid_per_submit=rate(len(sent - delivered), len(sent)),
            fixed=rate(len(delivered & wrong), len(wrong)),
            regressed=rate(len((sent - delivered) & passes), len(passes)),
            pair_delivered=rate(sum(set(x["matched"]) <= delivered for x in sub), len(sub)),
        )

    return {
        tag: metrics([p for p in pairs if b is None or p["fresh"] == b])
        for tag, b in [("all", None), ("fresh", True), ("stale", False)]
    }


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("root", type=Path)
    a.add_argument("--split", choices=["development"], default="development")
    group = a.add_mutually_exclusive_group(required=True)
    group.add_argument("--audit", type=Path, help="fresh output directory")
    group.add_argument("--predictions", type=Path)
    args = a.parse_args()
    if args.audit:
        audit(args.root, args.audit)
    else:
        print(json.dumps(score(args.root, args.split, lines(args.predictions)), indent=1))
