"""Stage a separate v3 runtime with tool checkpoints. No inherited live grant."""

import os
import shutil
import sys
from pathlib import Path

from co55_v2.stage import build

p = Path(__file__).resolve().parent


def stage(dest):
    build(dest)

    def change(name, old, new):
        f = dest / name
        s = f.read_text()
        if s.count(old) != 1:
            raise ValueError((name, old))
        f.write_text(s.replace(old, new))

    for source, target in [
        ("checkpoint.py", "overlay/work_checkpoint.py"),
        ("boundary.py", "overlay/work_boundary.py"),
        ("control.py", "work_control.py"),
    ]:
        shutil.copyfile(p / source, dest / target)
    change(
        "start_vm.py",
        '    "tool_watch.py",',
        '    "tool_watch.py",\n    "work_boundary.py",\n    "work_checkpoint.py",',
    )
    change(
        "start_vm.py",
        '"tool_watch.py"):',
        '"tool_watch.py","work_boundary.py","work_checkpoint.py"):',
    )
    change("guest.py", "nrequests = 0", "wirelock=threading.Lock()\nnrequests = 0")
    change(
        "guest.py",
        "        result = wire.exchange(req)",
        "        with wirelock:\n            result = wire.exchange(req)",
    )
    change(
        "guest.py",
        "        result=sp.run([sys.executable",
        "        from work_boundary import runner\n        result=runner(sp,wire,wirelock,p,[sys.executable",
    )
    change(
        "overlay/live.py",
        "        async def execute(command):",
        """        tool_count = 0
        async def execute(command):
            nonlocal tool_count""",
    )
    change(
        "overlay/live.py",
        '                                 stderr=result.stderr or ""))',
        """                                 stderr=result.stderr or ""))
                from work_boundary import checkpoint
                tool_count += 1
                await checkpoint(environment,self.out,start,tool_count)""",
    )
    change(
        "checks.py", """'fixture_v2.py')]""", """'fixture_v2.py','work_control.py')]"""
    )
    change(
        "pair_broker.py",
        "        if req['op']=='end':",
        """        if req['op']=='boundary':
            from work_control import boundary
            account=fixture.account if mode=='test' else meter.account
            wait=boundary(results,req,name,prior,account,mode=='test')
            w.send(dict(wait=wait))
            continue
        if req['op']=='end':""",
    )
    change(
        "pair_broker.py",
        "        srv.command='printf dry-ok'",
        """        srv.command='printf dry-ok > tb/restart.txt && cat tb/restart.txt' """,
    )
    change(
        "checks.py",
        """grant['experiment']=='gcd-v2'""",
        """grant['experiment']=='gcd-checkpoint-v3'""",
    )
    for f in dest.rglob("*.py"):
        compile(f.read_bytes(), str(f), "exec")


if __name__ == "__main__":
    os.umask(0o077)
    stage(Path(sys.argv[1]))
