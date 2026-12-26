"""One resumed B-only exploration, isolated from official results. Stage only."""

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

from .audit import check
from .stage import stage


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def read(p):
    return json.loads(p.read_bytes())


def build(dest):
    here = Path(__file__).resolve().parent
    root = dest.parent
    old = root / "gcd-redo"
    rescue = root / "gcd-recovery"
    check(old, rescue, rescue / "test2")
    stage(dest)

    def change(name, old, new):
        path = dest / name
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError((name, old))
        path.write_text(text.replace(old, new))

    def block(name, start, end, text):
        s = (dest / name).read_text()
        change(name, s[s.index(start) : s.index(end, s.index(start))], text)

    prior = read(old / "B/review.json")
    budget = read(old / "B/budget.json")
    a = read(old / "A/budget.json")
    carry = max(
        a["guard_micro"] + budget["guard_micro"],
        read(old / "B/member-start.json")["micro"]
        - read(old / "A/member-start.json")["micro"]
        + budget["delta_micro"],
    )
    assert (
        carry == 28616600
        and budget["guard_micro"] == 18726593
        and prior["checkpoints"] == 0
    )
    assert (
        not a["inflight_micro"]
        and not budget["inflight_micro"]
        and prior["agent_seconds"] == 1378.264
    )
    notice = "\n\nWorkspace status: This is a continuation of your interrupted attempt. Your own working files have been restored under /app. Inspect them and continue from the existing work."
    scope = read(dest / "scope.json")
    scope.update(
        experiment="gcd-B-explore",
        slots=[scope["slots"][1]],
        official=False,
        old_authorization_cny=100,
        additional_authorization_cny=0,
        previous_slot_micro=18726593,
        previous_pair_micro=carry,
        previous_guard_manifest=sha(old / "redo-files.json"),
        workpoint=sha(rescue / "B.point"),
        notice=notice,
        remaining_seconds=56221,
        previous_agent_seconds=1378.264,
        requires_separate_spend_authorization=False,
    )
    (dest / "scope.json").write_text(json.dumps(scope, indent=2))
    for src, name in [
        (here / "seed.py", "work_seed.py"),
        (rescue / "B.point", "source.point"),
        (rescue / "B.json", "source.json"),
    ]:
        shutil.copyfile(src, dest / "overlay" / name)
    change(
        "start_vm.py",
        '    "work_boundary.py",',
        '    "work_boundary.py",\n    "work_seed.py",\n    "source.point",\n    "source.json",',
    )
    change(
        "start_vm.py",
        '"work_boundary.py","work_checkpoint.py"):',
        '"work_boundary.py","work_checkpoint.py","work_seed.py","source.point","source.json"):',
    )
    change("start_vm.py", 'in ("test", "A", "B")', 'in ("test", "B")')
    change(
        "overlay/live.py",
        "        await require_inputs(environment, self.slot)",
        """        await require_inputs(environment, self.slot)
        from work_seed import restore
        await asyncio.to_thread(restore,self.out,self.slot)""",
    )
    change(
        "overlay/live.py",
        "57600 - (time.monotonic() - start)",
        "56221 - (time.monotonic() - start)",
    )
    change(
        "overlay/live.py",
        '        await session(\n            self.slot["route"],\n            prompt(self.slot),',
        '        async with asyncio.timeout(56221):\n            await session(\n            self.slot["route"],\n            prompt(self.slot)+'
        + repr(notice.encode())
        + ",",
    )
    change("pair_broker.py", "mode in ('A','B','test')", "mode in ('B','test')")
    change("pair_broker.py", "core.SLOTS[1 if mode=='B' else 0]", "core.SLOTS[1]")
    change(
        "pair_broker.py",
        "stage='pilot'",
        "stage='B_workspace_exploration',official=False,notice_sha256=core.plan.sha("
        + repr(notice.encode())
        + ")",
    )
    change("pair_broker.py", "pilot=50", "pilot=48")
    change(
        "pair_broker.py",
        "mock_cli.PROMPT=core.prompt(slot)",
        "mock_cli.PROMPT=core.prompt(slot)+" + repr(notice.encode()),
    )
    change("guest.py", "core.SLOTS[1 if h['mode']=='B' else 0]", "core.SLOTS[1]")
    change("audit.py", "core.SLOTS[int(binding['mode']=='B')]", "core.SLOTS[1]")
    change("test_offline.py", "self.slot=core.SLOTS[0]", "self.slot=core.SLOTS[1]")
    change(
        "test_offline.py",
        "request(self.req,[],core.SLOTS[1],self.data)",
        "request(self.req,[],core.SLOTS[0],self.data)",
    )
    change(
        "checks.py",
        "prompt=core.prompt(slot).decode()",
        "prompt=core.prompt(slot).decode()+" + repr(notice),
    )
    change("checks.py", "mode in ('A','B')", "mode=='B'")
    change("checks.py", "owner-v2.json", "owner-explore.json")
    change(
        "checks.py",
        """grant['experiment']=='gcd-checkpoint-v3'""",
        """grant['experiment']=='gcd-B-explore'""",
    )
    change(
        "checks.py",
        """grant['new_cny']==100""",
        """grant['new_cny']==0 and grant['old_pair_cny']==100 and grant['old_slot_cny']==48""",
    )
    change(
        "checks.py",
        """scope['slots']==[x['run_id'] for x in core.SLOTS[:2]]""",
        """scope['slots']==[core.SLOTS[1]['run_id']] and scope['official'] is False and scope['previous_pair_micro']==28616600 and scope['previous_slot_micro']==18726593""",
    )
    change(
        "checks.py",
        """for key in ['probe-CO55']+scope['slots']:""",
        """for key in ['probe-CO55']+[x['run_id'] for x in core.SLOTS[:2]]:""",
    )
    change(
        "checks.py",
        """files+=list((here/'overlay').glob('*.py'))""",
        """files+=list((here/'overlay').glob('*'))""",
    )
    block(
        "checks.py",
        "    allowed=set()",
        "def fetch_meter():",
        """    redo=here.parent/'gcd-redo'
    require(receipts.pin(redo/'redo-files.json')==scope['previous_guard_manifest'],'previous_manifest')
    for rel,sha in core.load(redo/'redo-files.json').items():
        require(receipts.pin(redo/rel)==sha,'previous_artifact')
    require(receipts.pin(here/'overlay/source.point')==scope['workpoint'],'workpoint')
    require(not any((here/'attempts').iterdir()),'one_exploration_only')
    require(not any((here.parent/'gcd-v2-live/attempts').iterdir()),'unexpected_spend')
    for arm in ('A','B'):
        balance=core.load(redo/arm/'budget.json')
        require(balance['inflight_micro']==0 and balance['final_meter_observed'],'unresolved')
    require(core.load(redo/'B/budget.json')['guard_micro']==18726593,'B_history')

""",
    )
    block(
        "checks.py",
        "        self.first=self.start",
        "        self.observe(self.start)",
        """        self.first=self.start
        self.account=Account(9890007)
        self.account.used=self.account.slot_used=18726593
        save(results/'carry.json',dict(slot_micro=18726593,pair_micro=28616600))
""",
    )
    change(
        "checks.py",
        """self.account.snapshot(change,now['micro']-self.first['micro'])""",
        """require(change>=0,'meter_regression')
        self.account.snapshot(18726593+change,28616600+change)""",
    )
    change(
        "review.py",
        """first=0 if vm.name=='A' else core.load(here/'A-exposure.json')['hold_for_A_micro']""",
        """first=9890007
    issued=slot_total=18726593""",
    )
    change(
        "review.py",
        """scientific_status='VALID' if valid else 'INCOMPLETE'""",
        """official=False,scientific_status='EXPLORATION' if valid else 'EXPLORATION_INCOMPLETE'""",
    )
    change(
        "dry_review.py",
        "t=tools(p)",
        """assert core.load(p/'restored.json')['workpoint']==core.load(here/'scope.json')['workpoint']
assert len(core.load(p/'restored.json')['restored'])==9
assert core.load(vm/'boundary-1.json')['point']
assert core.load(vm/'binding.json')['start']['official'] is False
t=tools(p)""",
    )
    change(
        "test_offline.py",
        "account.snapshot(18_000_000,18_000_000)",
        "account.previous=9890007\n            account.used=account.slot_used=18726593\n            account.snapshot(18726593,28616600)",
    )
    change(
        "test_offline.py",
        "verify(record,0,0,0)",
        "verify(record,18726593,18726593,9890007)",
    )
    change("test_offline.py", 'vm=dst/"A"', 'vm=dst/"B"')
    block(
        "test_offline.py",
        "            proof=review_budget.exposure",
        "if __name__=='__main__'",
        """            self.assertEqual(account.previous,9890007)
            self.assertLessEqual(record['prior_guard_micro']+record['slot_reserve_micro'],48000000)
            self.assertEqual(record['prior_pair_guard_micro'],28616600)
            with self.assertRaises(AssertionError):
                charges(dict(record,slot_booked_micro=1))

""",
    )
    for path in dest.rglob("*.py"):
        compile(path.read_bytes(), str(path), "exec")


if __name__ == "__main__":
    os.umask(0o077)
    build(Path(sys.argv[1]))
