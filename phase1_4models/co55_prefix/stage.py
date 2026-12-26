"""Build a separate, B-only runtime, with no previous grant or live ledger."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

pkg = Path(__file__).resolve().parent


def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def read(f):
    return json.loads(f.read_bytes())


def stage(n):
    c = n.parent / "gcd-B-explore"
    u = n.parent / "gcd-B-workpoint"
    for folder in (c, u):
        subprocess.run(
            ["sha256sum", "--quiet", "-c", "FINAL_SHA256SUMS"], cwd=folder, check=True
        )
    assert not (n / "attempts").exists()
    (n / "attempts").mkdir(mode=0o700)
    for name in ("test_prefix.py", "replay.py", "launch_check.py"):
        shutil.copyfile(pkg / name, n / name)
    for f in c.iterdir():
        if f.is_file() and (
            f.suffix == ".py"
            and f.name not in ["before.py", "launch_check.py"]
            or f.name
            in [
                "guest-original.sh",
                "calibration.json",
                "docker-delta.json",
                "rates.json",
                "scope.json",
            ]
        ):
            shutil.copyfile(f, n / f.name)
    shutil.copytree(c / "overlay", n / "overlay")
    for src, dest in [
        (u / "B.json", "overlay/source.json"),
        (u / "B.point", "overlay/source.point"),
        (pkg.parent / "co55_recovery/checkpoint.py", "overlay/work_checkpoint.py"),
        (pkg / "budget.py", "budget_v2.py"),
        (pkg / "meter_prefix.py", "meter_prefix.py"),
    ]:
        shutil.copyfile(src, n / dest)

    def edit(name, a, b):
        p = n / name
        s = p.read_text()
        assert a in s, (name, a)
        p.write_text(s.replace(a, b))

    scope = read(c / "scope.json")
    previous = read(c / "B/budget.json")
    assert (
        previous["inflight_micro"] == previous["slot_inflight_micro"] == 0
        and previous["final_meter_observed"]
    )
    assert (
        previous["guard_micro"] == 33182100
        and scope["previous_pair_micro"] - scope["previous_slot_micro"] == 9890007
    )
    assert read(u / "check/raw/verified.json")["workpoint"] == sha(
        n / "overlay/source.point"
    )
    assert (
        read(c / "independent.json")["verified"]
        and read(c / "B/review.json")["checkpoints"] == 0
    )
    assert (
        read(c / "B/review.json")["agent_seconds"] == 1102.445
        and scope["previous_agent_seconds"] == 1378.264
    )
    notice = (
        scope["notice"]
        + " The recovered files include src/gcd.v, tb/tb_gcd.v, constraint.sdc, flow/, out/gcd_synth.v, out/gcd_synth.json, out/synth.log and model/cyc.py. The previous session already surveyed the environment. Persist work in /app as you proceed."
    )
    scope.update(
        experiment="gcd-B-prefix",
        previous_pair_micro=43072107,
        previous_slot_micro=33182100,
        previous_agent_seconds=2480.709,
        remaining_seconds=55119,
        policy="settled-prefix-full-pair",
        workpoint=sha(u / "B.point"),
        parent_manifest=sha(c / "FINAL_SHA256SUMS"),
        source_manifest=sha(u / "FINAL_SHA256SUMS"),
        notice=notice,
    )
    (n / "scope.json").write_text(json.dumps(scope, indent=2))
    for name in ["overlay/live.py", "checks.py", "pair_broker.py"]:
        edit(name, repr(read(c / "scope.json")["notice"]), repr(notice))
    edit("overlay/live.py", "56221", "55119")
    edit(
        "overlay/work_seed.py",
        "progress['completed_tools']!=28 or progress['paid_posts']!=28",
        "progress['cumulative_tools']!=39 or progress['cumulative_posts']!=38",
    )
    edit("overlay/work_seed.py", "len(files)!=9", "len(files)!=10")
    edit("dry_review.py", "['restored'])==9", "['restored'])==10")
    edit("checks.py", "'gcd-B-explore'", "'gcd-B-prefix'")
    edit(
        "checks.py",
        "'work_control.py'",
        "'work_control.py','meter_prefix.py','independent.py'",
    )
    for name in ["checks.py", "review.py", "test_offline.py"]:
        edit(name, "18726593", "33182100")
        if name != "review.py":
            edit(name, "28616600", "43072107")
    edit(
        "checks.py",
        "require(core.load(redo/'B/budget.json')['guard_micro']==33182100,'B_history')",
        """require(core.load(redo/'B/budget.json')['guard_micro']==18726593,'B_history')
    parent=here.parent/'gcd-B-explore'
    require(receipts.pin(parent/'FINAL_SHA256SUMS')==scope['parent_manifest'],'B_exploration_history')
    prior=core.load(parent/'B/budget.json')
    require(prior['guard_micro']==33182100 and prior['inflight_micro']==prior['slot_inflight_micro']==0 and prior['final_meter_observed'],'prior_unresolved')
    require(core.load(parent/'independent.json')['verified'] and core.load(parent/'B/review.json')['gateway_posts']==10,'prior_audit')
    require(core.load(here/'overlay/source.json')['progress']['cumulative_posts']==38,'prior_chain')""",
    )
    edit("test_offline.py", '"x"*450000', '"x"*192000')
    edit(
        "review_budget.py",
        "base = upper + 10000",
        """if row['anchor_seq'] is None:
        assert row['input_limit']==size+4096
    else:
        assert row['anchor_seq']==row['seq']-1 and row['prefix_sha256'] and row['anchor_input']>0
        assert row['input_limit']==4096+min(size,row['anchor_input']+row['history_output']+row['suffix_bytes'])
    base = row['input_limit']*56 + output*140 + 10000""",
    )
    edit("review_budget.py", '<= row["input_bytes"] + 4096', '<= row["input_limit"]')
    edit(
        "independent.py",
        "    slot_book=before['guard_micro']",
        """    ancestor=read(h.parent/'gcd-B-explore/B/budget.json')
    assert ancestor['guard_micro']==33182100 and ancestor['inflight_micro']==0
    slot_book=ancestor['guard_micro']""",
    )
    edit(
        "independent.py",
        "    for idx in range(1,n+1):",
        """    def input_limit(r,prev,emitted):
        length=r['input_bytes']
        if r['anchor_seq'] is None:
            amount=length
        else:
            assert prev and r['anchor_seq']==prev['seq'] and r['prefix_sha256']==prev['context_sha256']
            assert prev['observed']=='anthropic/claude-opus-5.5' and prev['stream_complete']
            last=prev['usage']
            anchor=sum(last[k] for k in ('input_tokens','cache_read_input_tokens','cache_creation_input_tokens'))
            extra=emitted-last['output_tokens']
            assert r['anchor_input']==anchor and r['history_output']==extra and r['suffix_bytes']>=256
            amount=min(length,anchor+extra+r['suffix_bytes'])
        assert r['input_limit']==amount+4096
        return amount+4096
    for idx in range(1,n+1):""",
    )
    edit(
        "independent.py",
        "raw=56*(row['input_bytes']+4096)+140*row['max_output']+10000",
        """cap=input_limit(row,previous,out_tokens-d)
        assert a+b+c<=cap
        raw=56*cap+140*row['max_output']+10000""",
    )
    edit(
        "independent.py",
        "max(slot_book,denied['delta_micro'])+raw+10000",
        "max(slot_book,denied['delta_micro'])+56*input_limit(denied,previous,out_tokens)+140*denied['max_output']+10000",
    )
    edit(
        "independent.py",
        "old=h.parent/'gcd-redo/attempts'/source['identity']['attempt']",
        "old=h.parent/'gcd-B-explore/attempts'/source['identity']['attempt']",
    )
    edit(
        "independent.py",
        "    assert len(list((h/'B').glob('boundary-",
        """    prior_bodies={read(f)['body_sha256'] for f in (h.parent/'gcd-redo/attempts').glob('*-B-*/post-*.json')}
    assert len(prior_bodies)==28 and not bodies.intersection(prior_bodies)
    assert len(list((h/'B').glob('boundary-""",
    )
    # Restore the EXACT previous slot register. Pair margin stays in the pair register.
    scope["previous_slot_micro"] = max(
        previous["slot_usage_micro"], previous["delta_micro"]
    )
    scope["previous_padded_micro"] = previous["guard_micro"]
    assert scope["previous_slot_micro"] == 30789512
    (n / "scope.json").write_text(json.dumps(scope, indent=2))
    edit(
        "checks.py",
        "scope['previous_slot_micro']==33182100",
        "scope['previous_slot_micro']==30789512 and scope['previous_padded_micro']==33182100",
    )
    edit(
        "checks.py",
        "prior['guard_micro']==33182100",
        "max(prior['slot_usage_micro'],prior['delta_micro'])==30789512 and prior['guard_micro']==33182100",
    )
    edit(
        "checks.py",
        "self.account.used=self.account.slot_used=33182100",
        "self.account.used=33182100\n        self.account.slot_used=30789512",
    )
    edit(
        "checks.py",
        "slot_micro=33182100,pair_micro",
        "slot_micro=30789512,padded_micro=33182100,pair_micro",
    )
    edit("checks.py", "snapshot(33182100+change", "snapshot(30789512+change")
    edit(
        "review.py",
        "issued=slot_total=33182100",
        "issued=33182100\n    slot_total=30789512",
    )
    edit(
        "independent.py",
        "slot_book=ancestor['guard_micro']",
        "slot_book=max(ancestor['slot_usage_micro'],ancestor['delta_micro'])\n    assert slot_book==30789512",
    )
    edit("independent.py", "book=slot_book", "book=ancestor['guard_micro']")
    edit(
        "test_offline.py",
        "account.used=account.slot_used=33182100",
        "account.used=33182100\n            account.slot_used=30789512",
    )
    edit(
        "test_offline.py", "snapshot(33182100,43072107)", "snapshot(30789512,43072107)"
    )
    edit(
        "test_offline.py",
        "verify(record,33182100,33182100",
        "verify(record,30789512,33182100",
    )
    edit("test_offline.py", '"x"*192000', '"x"*235000')
    for path in n.rglob("*.py"):
        compile(path.read_bytes(), str(path), "exec")
    print("Prepared B only, ten-member point, no grant")


if __name__ == "__main__":
    os.umask(0o077)
    stage(Path(sys.argv[1]))
