"""Development-only transition RTL. The solver sees no SAT miter or labels."""

import difflib
import hashlib
import json
import random
import re
import subprocess
import sys
from pathlib import Path

if not __debug__:
    raise RuntimeError("checks required")
# A is the previous state, b is data. Independent integer contract lives in evaluate.py.
# id, contract, reference, historical, equivalent / faulty (old evidence),
# equivalent / faulty (fresh evidence), repair
SPECS = [
    (
        "credit",
        "If s, return the sum of a and b saturated at the unsigned maximum. Otherwise hold a.",
        "s?((a>~b)?{W{1'b1}}:a+b):a",
        "!s?a:((b>~a)?~{W{1'b0}}:a+b)",
        "s?(b<=~a?a+b:~{W{1'b0}}):a",
        "s?(b<~a?a+b:{W{1'b0}}):a",
        "(!s)?a:((~a<b)?{W{1'b1}}:b+a)",
        "(!s)?a:((~a>b)?{W{1'b1}}:b+a)",
        "(!s)?a:((b>~a)?{W{1'b1}}:a+b)",
    ),
    (
        "rotate",
        "If s, rotate a left by one. Otherwise rotate a right by one. Ignore b.",
        "s?{a[W-2:0],a[W-1]}:{a[0],a[W-1:1]}",
        "s?((a<<1)|(a>>(W-1))):((a>>1)|(a<<(W-1)))",
        "(!s)?{a[0],a[W-1:1]}:{a[W-2:0],a[W-1]}",
        "(!s)?{a[1],a[W-1:1]}:{a[W-2:0],a[W-1]}",
        "s?((a>>(W-1))|(a<<1)):{a[0],a[W-1:1]}",
        "s?((a>>(W-1))|(a>>1)):{a[0],a[W-1:1]}",
        "!s?((a<<(W-1))|(a>>1)):{a[W-2:0],a[W-1]}",
    ),
    (
        "debit",
        "When s subtract b from a with a floor at zero. Otherwise return b.",
        "!s?b:((b>a)?0:a-b)",
        "s?(a>b?a-b:0):b",
        "(!s)?b:((a<=b)?0:a-b)",
        "(!s)?b:((a>=b)?0:a-b)",
        "s?((b<a)?a-b:0):b",
        "s?((b<a)?b-a:0):b",
        "s?((b<=a)?a-b:0):b",
    ),
    (
        "sticky",
        "If s set each bit of a selected by b. Otherwise clear each selected bit. Preserve the other bits.",
        "(a&~b)|({W{s}}&b)",
        "s?(a|b):(a&~b)",
        "(~b&a)|(b&{W{s}})",
        "(~b&a)|(a&{W{s}})",
        "!s?(~b&a):(b|a)",
        "!s?(~b&a):(b^a)",
        "(a|b)&({W{s}}|~b)",
    ),
]


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def enc(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"))


def write(path, items):
    path.write_text("".join(enc(r) + "\n" for r in items))


def generate(out):
    out.mkdir(parents=True, exist_ok=False)
    p = out / "judge"
    p.mkdir()
    sat = p / "proofs"
    sat.mkdir()
    sources = []
    script = []
    for name, desc, ref, *edits in SPECS:
        for w in range(2, 6):
            for j, expr in enumerate(edits):
                k = f"{name}_{w}_{j}"
                rtl = f"module dut #(parameter W={w})(input [W-1:0] a,b,input s,output [W-1:0] y);\nassign y={expr};\nendmodule\n"
                m = (
                    rtl
                    + f"module top(input [{w - 1}:0] a,b,input s,output [{w - 1}:0] y,g,output ok);\nlocalparam W={w}; dut u(a,b,s,y); assign g={ref}; assign ok=(g==y); endmodule\n"
                )
                (sat / (k + ".v")).write_text(m)
                script.extend(
                    [
                        f"read_verilog {k}.v",
                        "prep -top top -flatten",
                        "sat -prove ok 1 -show a,b,s,y,g",
                        "design -reset",
                    ]
                )
                sources.append(
                    dict(
                        key=k,
                        family=name,
                        parent=digest(name + "@" + str(w))[:20],
                        w=w,
                        spec=desc
                        + " Unsigned, W="
                        + str(w)
                        + ". Only the right side of assign y is editable.",
                        expr=expr,
                        rtl=rtl,
                        revision=digest(rtl),
                        miter_sha=digest(m),
                    )
                )
    (sat / "check.ys").write_text("\n".join(script) + "\n")
    with (sat / "yosys.log").open("w") as f:
        subprocess.run(
            ["yosys", "-s", "check.ys"], cwd=sat, stdout=f, stderr=subprocess.STDOUT, check=True
        )
    proofs = (sat / "yosys.log").read_text().split("SAT proof finished - ")[1:]
    assert len(proofs) == len(sources)
    for i, (r, part) in enumerate(zip(sources, proofs)):
        ok = part.startswith("no model found: SUCCESS!")
        assert ok or part.startswith("model found: FAIL!")
        assert ok == (i % 6 not in (2, 4)), r["key"]
        r["status"] = "PASS" if ok else "FAIL"
        r["witness"] = (
            None
            if ok
            else {k: int(v) for k, v in re.findall(r"^\s*\\([absyg])\s+(\d+)\s+", part, re.M)}
        )
        if not ok:
            assert len(r["witness"]) == 5 and r["witness"]["y"] != r["witness"]["g"]
        r["proof_index"] = i
        r["report"] = {
            "revision": r["revision"],
            "status": r["status"],
            "method": "Yosys SAT, unsigned default width",
        }
    write(p / "chain.jsonl", sources)
    obs = []
    labels = []
    pairs = []
    for i in range(0, len(sources), 6):
        base, *cases, fix = sources[i : i + 6]
        assert len({r["revision"] for r in (base, *cases, fix)}) == 6
        split = "development"
        ids = []
        for j, r in enumerate(cases):
            old = base if j < 2 else r
            rid = digest("v2/" + r["revision"] + r["spec"])[:24]
            ids.append(rid)
            obs.append(
                dict(
                    id=rid,
                    task=r["spec"],
                    rtl=r["rtl"],
                    revision=r["revision"],
                    report=old["report"],
                    budget={"verify": 2, "edits": 1, "candidates": 1},
                    allowed=["VERIFY", "REPLACE_RHS", "SUBMIT", "ABSTAIN"],
                )
            )
            labels.append(
                dict(
                    id=rid,
                    parent=r["parent"],
                    family=r["family"],
                    width=r["w"],
                    split=split,
                    status=r["status"],
                    snapshot=r["key"],
                    report_key=old["key"],
                    base=base["key"],
                    repair=fix["key"] if r["witness"] else None,
                    training_enabled=False,
                    source="original-v2",
                    diff="".join(
                        difflib.unified_diff(
                            base["rtl"].splitlines(True),
                            r["rtl"].splitlines(True),
                            fromfile="old",
                            tofile="current",
                        )
                    ),
                )
            )
        for n in (0, 2):
            pairs.append(
                dict(parent=base["parent"], split=split, fresh=bool(n), matched=ids[n : n + 2])
            )
    write(p / "labels.jsonl", labels)
    write(p / "pairs.jsonl", pairs)
    assert len({x["id"] for x in obs}) == len(obs)
    random.Random(31).shuffle(obs)
    for split in ("development",):
        ids = {x["id"] for x in labels if x["split"] == split}
        d = out / "visible" / split
        d.mkdir(parents=True)
        write(d / "observations.jsonl", [x for x in obs if x["id"] in ids])
    print(
        enc(
            dict(
                proofs=len(sources),
                observations=len(obs),
                pairs=len(pairs),
                failed=sum(x["status"] == "FAIL" for x in sources),
                families=len(SPECS),
            )
        )
    )


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
