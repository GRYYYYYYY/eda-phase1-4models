"""Plan and validate. Python 3.10+ stdlib. No credential, real inference or EDA access."""
from pathlib import Path
import csv, json, io, hashlib, argparse
from collections import Counter

ROOT=Path(__file__).resolve().parent
PIN="f3bbecdc3f7805ac51711cc6afc59c52d3067754"
DESIGNS=("gcd","axis-arb-mux","dds","i2c")
ROUTES={
    "CO55":("claude-code","classic","claude-opus-5-5",0),
    "XS61":("codex-cli","classic","gpt-6.1-sol",1),
    "CF52":("claude-code","frontier","claude-fable-5-2",1),
    "XA63":("codex-cli","frontier","gpt-6.3-astra",0),
}
MANIFEST=ROOT/"phase1_96.csv"
def check(ok,why):
    if not ok:raise SystemExit("STOP: "+why)
def sha(b):return hashlib.sha256(b).hexdigest()

def frozen(checkout=None):
    extra=(ROOT/"prompts/B_appendix.txt").read_bytes()
    check(sha(extra)=="714be024df62ba1ccc847f6bf3f12c05d6dd319f519117e06b45e407162b6c23","B text changed")
    # The public package only contains the development inputs' digests.
    # The complete allocation table remains in the private experiment.
    ref=json.loads((ROOT/"upstream_hashes.json").read_text())
    check(set(ref)=={d+"/"+k for d in DESIGNS for k in ("instruction.md","task.toml")},"development tasks")
    if checkout:
        import subprocess
        commit=subprocess.check_output(["git","-C",str(checkout),"rev-parse","HEAD"],text=True).strip()
        check(commit==PIN,"upstream HEAD")
        for key,record in ref.items():
            path=checkout/"tasks/spec2gds/digital"/key
            check(not path.is_symlink() and path.is_file(),"upstream input "+key)
            data=path.read_bytes()
            check(sha(data)==record["sha256"],"upstream version "+key)
            if key.endswith(".md"):
                check(sha(data+b"\n\n"+extra)==record["with_checklist_sha256"],"B composition "+key)
    return ref

def generate(ref):
    out=[]
    for r in range(3):
        for d,design in enumerate(DESIGNS):
            k=(r+d)%4
            keys=list(ROUTES)
            for route in keys[k:]+keys[:k]:
                harness,tier,mid,flip=ROUTES[route]
                pair=f"p1v2-{design}-{route}-r{r+1}"
                for arm in ("AB" if (r+d+flip)%2==0 else "BA"):
                    obs=ref[design+"/instruction.md"]
                    out.append(dict(order=len(out)+1,phase="pilot" if r==d==0 else "expansion",
                        run_id=pair+"-"+arm,pair_id=pair,design=design,route=route,client=harness,
                        tier=tier,canonical_model=mid,requested_effort="high",repeat=r+1,condition=arm,
                        max_seconds=57600,checkpoint_cap=12 if d==0 else 50,
                        user_prompt_sha256=obs["sha256" if arm=="A" else "with_checklist_sha256"],
                        training_use="evaluation_only"))
    return out

def verify(rows):
    check(len(rows)==len({r["run_id"] for r in rows})==96,"slot count")
    check(len({r["pair_id"] for r in rows})==48,"pair count")
    check(len({(r["route"],r["repeat"],r["design"],r["condition"]) for r in rows})==96,"coverage")
    check(Counter(x["phase"] for x in rows)=={"pilot":8,"expansion":88},"stage counts")
    for x,y in zip(rows[::2],rows[1::2]):
        check(x["pair_id"]==y["pair_id"] and {x["condition"],y["condition"]}=={"A","B"},"pair")
        check(x["user_prompt_sha256"]!=y["user_prompt_sha256"],"identical prompts")
    for route in ROUTES:
        check(Counter(x["condition"] for x in rows[::2] if x["route"]==route)=={"A":6,"B":6},"ordering")
    for d in DESIGNS:
        for i in (1,2,3):
            block=[x for x in rows[::2] if x["design"]==d and x["repeat"]==i]
            for group in ("client","tier"):
                check(len({(x[group],x["condition"]) for x in block})==4,"first-arm balance")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--checkout",type=Path,help="local IC-ATLAS source root")
    p.add_argument("--create-if-missing",action="store_true")
    args=p.parse_args()
    rows=generate(frozen(args.checkout))
    verify(rows)
    buf=io.StringIO(newline="")
    w=csv.DictWriter(buf,fieldnames=list(rows[0]),lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    expected=buf.getvalue().encode("utf8")
    if args.create_if_missing and not MANIFEST.exists():
        with MANIFEST.open("xb") as f:f.write(expected)
    check(MANIFEST.is_file() and MANIFEST.read_bytes().replace(b"\r\n",b"\n")==expected,"manifest mismatch or missing")
    print("PLAN_OK | 4 models | 4 designs | 48 pairs | 8 pilot + 88 expansion | calls=0")
    if args.checkout:print("CHECKOUT_OK | 8 upstream files and A/B prompt digests verified")
    print("sha256",sha(expected))

if __name__=="__main__":
    main()
