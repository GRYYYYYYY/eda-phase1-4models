import os, time, sys, subprocess, datetime, platform
from .gate import *
LOCK='control/protocol.lock.json'
RUN='P2A-1230-1958'
MODELS=['Qwen2.5-3B-Instruct','Qwen2.5-Coder-7B-Instruct']
def statmodels():
    stats={}
    for name in MODELS:
        d=P('/tmp/p2a-home/models')/name
        for line in P('control/'+name+'.sha256').read_text().splitlines():
            digest,obj=line.split()
            s=(d/obj).stat()
            assert not s.st_mode&0o222
            stats[name+'/'+obj]=[digest,s.st_size,s.st_mtime_ns]
    return stats
def freeze():
    inputs='''control/design.md control/card control/clean control/fit control/probejob control/sandbox control/job
control/requirements.lock control/bindings.json control/admitted.jsonl control/probes.jsonl control/probe_actions.jsonl control/probe_actions.sha256
control/dev/W0.jsonl control/dev/teacher_dev.jsonl control/dev/dev.json data/factors.lock data/parents.jsonl data/rights.jsonl data/policy.py data/visible.jsonl data/lineage.jsonl data/tools.jsonl data/truth.jsonl data/physical.jsonl data/audit.a1.json
train/plan.json train/sft.jsonl train/dev.jsonl train/smoke.json train/fit.py teacher/plan.json judge/precommit.json judge/commit.json judge/accepted.jsonl judge/receipt_A.json judge/similarity.json
src/phase2a/engine.py src/phase2a/gate.py src/phase2a/lock.py src/phase2a/dev.py'''.split()
    inputs+=['control/'+x+'.sha256' for x in MODELS]
    inputs+=list(map(str,sorted(P('teacher').glob('*.py'))))
    inputs+=list(map(str,sorted(P('judge').glob('*.py'))))
    hashes={k:h(k) for k in inputs}
    template=read('protocol.template.json')
    pt=read('train/plan.json')
    assert pt['fit_sha256']==h('train/fit.py') and pt['bindings']['renderer']==h('src/phase2a/engine.py')
    assert not any(item['unmatched'] for item in pt['donor_matches'])
    par={i:r for r in lines('data/parents.jsonl') for i in r['ids']}
    assert all(all(par[item['anchor']][k]==par[item['donor']][k] for k in ('project','stage','target','policy')) for item in pt['donor_matches'])
    pr=lines('control/probes.jsonl')
    assert len(set((r['files']['src.v'],r['files']['gate.v']) for r in pr))==64
    assert len(set(enc({k:v for k,v in r['visible'].items() if k!='id'} | {'obs':r['tools']['check']}) for r in pr))==64
    assert not {r['truth']['parent'] for r in pr}&{r['parent'] for r in lines('train/sft.jsonl')}
    assert read('judge/similarity.json')['above_threshold']==0
    assert read('teacher/plan.json')['action_table_sha256']==h('control/probe_actions.jsonl')
    assert not P('control/probe_ok.jsonl').exists()
    put(LOCK,dict(batch='P2A-1230-1958-b02',status='LOCKED',run_id=RUN,utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),sources=template['sources'],scope=template['scope'],limits=template['proposed_local_caps_if_adopted'],resource='CPU only via taskset; no GPU or paid services',deadline='2027-01-01T19:58Z',runtime=platform.python_version(),models=MODELS,local_files=statmodels(),estimands=template['estimands'],arms=['W1','W2','W2-U'],seeds=[17,29,43],recipe=pt['recipe'],loss_tokens=256,eval_seed=101,blind=dict(projects=6,primary=96,diag=24,measure='all 4-stage greedy actions, bounded EDA',caps=[4,4,4,1,300],controls=['report','submit','abstain','verify','dependency','length','path','W0+dependency','W0+verify'],retry=0,shuffle_seed=99271,boot_seed=1230,bootstrap=10000,second_seal='before first blind access, immutable matrix and analysis'),teacher=dict(policy='C=V on feasible stale or absent else R',students=['W0','W2-17'],states=64,conditional_seeds=[101,103,107],selection='see teacher/plan.json'),details='control/design.md',files=hashes))
    atomic('control/lock/protocol.sha256',h(LOCK)+'\n')
    print('locked',h(LOCK))
def verify():
    assert h(LOCK)==P('control/lock/protocol.sha256').read_text().strip()
    l=read(LOCK)
    assert l['local_files']==statmodels()
    for p,d in l['files'].items():
        assert h(p)==d,p
    assert time.time()+600<datetime.datetime.fromisoformat('2027-01-01T19:58:00+00:00').timestamp()
    return l
if __name__=='__main__':
    if 'freeze' in sys.argv:freeze()
    verify()
