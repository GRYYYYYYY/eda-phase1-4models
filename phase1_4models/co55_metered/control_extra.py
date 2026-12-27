"""Broker-side validation of a guest-verified recovery boundary."""
import json
import re
from pathlib import Path

from pair_budget import require
from lineage import sync

def record(folder,req,attempt,prior,account,fixture,barrier,write):
    n,point=req['tool'],req['point']
    outcome=req['outcome']
    rc=outcome['exit']
    require(type(rc) is int and type(n) is int and 0<n<=sum(len(r['tools']) for r in prior)
            and req['attempt']==attempt and not account.inflight,'settled_tool')
    require(all(re.fullmatch('[a-f0-9]{64}',outcome[k]) for k in ('command_hash','result_hash','failure_key')),
            'outcome_digest')
    tool=barrier.tools+n
    log=barrier.log
    path=folder/f'boundary-{n}.json'
    failure=folder/f'capture-failed-{n}.json'
    if point is None:
        require(not path.exists(),'previously_verified')
        if not failure.exists():
            write(failure,dict(tool=n,attempt=attempt,exit=rc,previous=log.head()['point']))
            sync(folder)
        barrier.after_boundary(n,None,rc)
        return False
    require(all(re.fullmatch('[a-f0-9]{64}',v) for v in (point,outcome['temporary'],outcome['design']))
            and outcome['members']>0,'capture_metadata')
    sync(folder)
    if failure.exists() and log.head()['point']!=point:
        failed=json.loads(failure.read_bytes())
        require(failed==dict(tool=n,attempt=attempt,exit=rc,previous=log.head()['point'])
                and outcome['retried']>0,'wrong_recovery')
        with log._write():
            require(not log.pending() and log.head()['tools']==tool and
                    log.db.execute('UPDATE checkpoints SET point=? WHERE tool=? AND point IS NULL AND rc=?',
                                   (point,tool,rc)).rowcount==1,'invalid_repair')
            log.db.execute('UPDATE head SET point=? WHERE tools=?',(point,tool))
            log._emit('RECOVERED',f'capture:{tool}')
    if barrier.after_boundary(n,point,rc)!='RECORDED':
        return None
    if outcome['skipped']:
        log.incident('CHECKPOINT_FAILED',f'optional-temporary:{tool}')
    if n>1:
        previous=json.loads((folder/f'boundary-{n-1}.json').read_bytes())['outcome']
        if not rc and previous['exit']:
            log.incident('RECOVERED',f'normal-exit:{tool}')
        if previous['design']==outcome['design']:
            same_error=(rc and previous['exit']==rc and previous['failure_key']==outcome['failure_key'])
            # A single nonzero shell exit is a tool result. Intercept only a repeated
            # failure or a persistent identical no-change command/result cycle.
            repeat=0
            for j in range(n-1,0,-1):
                old=json.loads((folder/f'boundary-{j}.json').read_bytes())['outcome']
                if any(old[k]!=outcome[k] for k in ('design','command_hash','result_hash')):break
                repeat+=1
            if same_error or repeat>=2:
                log.incident('NO_PROGRESS',f'tool:{tool}')
                flag=folder/'pause.json'
                if not flag.exists():
                    write(flag,dict(attempt=attempt))
    return None
