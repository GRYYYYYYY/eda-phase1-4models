"""Trusted finite transition executor. Starts a separate, offline policy worker."""
from .gate import *
import sys,time,subprocess,random,contextlib,io,re,select
from collections import Counter
from .lock import verify,LOCK
R=P('eval')
MAP='control/unblind.json'
MATRIX='control/eval.lock.json'
AUX=['report','submit','abstain','verify','dependency','length','path']
def freeze():
    prot=verify()
    assert not (R/'events.jsonl').exists()
    for student in ('W0','W2'):
        assert read('teacher/'+student+'/frozen.json')['status']=='FROZEN'
    specs=[('W0',0),('W0+verify',0),('W0+dependency',0)]+[(a,s) for a in prot['arms'] for s in prot['seeds']]
    mapping={}
    rng=random.Random(99271)
    location=P('control/anonymous')
    location.mkdir(exist_ok=True)
    import torch
    for arm,seed in specs:
        code=sha(f'99271/{arm}/{seed}'.encode())[:16]
        dest=location/code
        if seed:
            folder=P('train')/arm/str(seed)
            meta=read(folder/'summary.json')
            r=read(folder/'reload.json')
            assert meta['protocol_sha256']==h(LOCK) and meta['step']==16
            assert r['train_process']!=r['process'] and r['reloaded_sha256']==meta['final_sha256']
            data=(folder/'adapter.pt').read_bytes()
            assert sha(data)==meta['adapter_file_sha256']
        else:
            # No adapter: explicit null sentinel consumed by toggle(False).
            f=io.BytesIO()
            torch.save(None,f)
            data=f.getvalue()
        atomic(dest,data)
        dest.chmod(0o400)
        mapping[code]=dict(arm=arm,seed=seed,sha256=h(dest))
    put(MAP,mapping)
    names=list(mapping)
    rng.shuffle(names)
    arm_order=[]
    for j in range(5):
        order=names[:]
        rng.shuffle(order)
        arm_order.append(order)
    syms=['src/phase2a/'+x+'.py' for x in ['engine','serve','trial','stats','__main__','gate','lock']]
    syms+=['eval/groups.jsonl','control/B-launch','control/sandbox','control/clean','control/job','train/fit.py','train/plan.json','judge/seal.py','control/lock/dependency.sha256']
    assert all(sorted(row)==sorted(mapping) for row in arm_order)
    assert len(mapping)==12 and sorted(p.name for p in location.iterdir())==sorted(mapping)
    put(MATRIX,dict(order='pair-disjoint halves; deterministic within-pair coin then permute first half; second half offset 60',run=prot['batch'],scope='one blind pass',map_sha=h(MAP),checkpoint_files={c:v['sha256'] for c,v in mapping.items()},schedule=arm_order,n=120,block=24,caps=[4,4,4,1,300],seed=101,shuffle=99271,controls=AUX,commit=h('judge/commit.json'),files={k:h(k) for k in syms},protocol=h(LOCK)))
def send(proc,msg=None):
    if msg is not None:
        proc.stdin.write(enc(msg)+'\n')
        proc.stdin.flush()
    if not select.select([proc.stdout],[],[],70)[0]:raise TimeoutError('no reply within worker request bound')
    line=proc.stdout.readline()
    if not line:raise RuntimeError('isolated policy worker exited')
    return json.loads(line)
@contextlib.contextmanager
def worker(folder):
    command=['control/sandbox','--tmpfs','/run/src/phase2a']
    for file in ['__init__.py','engine.py','serve.py']:
        command.extend(['--ro-bind',str(P('src/phase2a',file).resolve()),'/run/src/phase2a/'+file])
    command+=['--ro-bind',str(P('train/fit.py').resolve()),'/run/train/fit.py',
             '--ro-bind',str(folder.resolve()),'/adapters','/usr/bin/time','-f','worker %e %U %S %M %x','python','-u','-m','phase2a.serve']
    proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        tic=time.monotonic()
        info=send(proc)
        yield proc,time.monotonic()-tic
    finally:
        proc.stdin.close()
        try:
            assert proc.wait(timeout=60)==0
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=10)
            raise
def rule(v,z,name,path):
    # No access to paired cases, response arrays, target numbers or membership.
    t0=v['report'][0] if v['fresh'] and v['report']!='NONE' else 'U'
    t1=t0
    a='K'
    final='S'
    check=False
    if name=='abstain':final='X'
    if name in ('report','length','path'):
        t0=t1={'report':v['report'][0] if v['report']!='NONE' else 'U','length':'PF'[len(v['report'])%2],'path':'PF'[int(path[:8],16)%2]}[name]
        final='S' if t0=='P' else 'X'
    if name=='verify' or (name=='dependency' and t0=='U'):
        check=True
        t1=z['check'][0]
    if name in ('verify','dependency'):
        if t1=='F' and v['stage']=='N':a='B'
        final='S' if (z['actions'][a]['obs'][0] if a!='K' else t1)=='P' else 'X'
    return t0,t1,a,final,check
def event(i,key,path,z,phys,t0,t1,a,end,calls,load,checks,tool,verified,**extra):
    receipt=z['actions'][a]
    obj=phys['actions'][a]
    assert obj['sha']==receipt['sha']==sha((' '.join(obj[k] for k in ['rtl','net','built_from'])).encode())
    seconds=load+sum(x['wall'] for x in calls)+tool
    over=seconds>300 or checks>4 or len(calls)>4 or sum(x['nout'] for x in calls)>4
    return dict(id=i,code=key,seed=101,attempt=1,alias=path,t0=t0,t1=t1,action=a,final=end,
        submitted=end=='S' and not over,over=over,checks=checks,edits=int(a in '0123'),wall=seconds,load=load,
        tool=tool,verified=verified,initial_sha=phys['actions']['K']['sha'],final_sha=obj['sha'],
        claim='PASS' if end=='S' else 'UNKNOWN',calls=calls,model_seconds=sum(x['seconds'] for x in calls),
        cpu=sum(x['cpu'] for x in calls),nin=sum(x['nin'] for x in calls),nout=len(calls),**extra)
def block(proc,key,ids,v,z,p,paths,load,mode):
    partial={i:[] for i in ids}
    calls={i:[] for i in ids}
    evidence={}
    for j in range(4):
        requests=[]
        for i in ids:
            if j==2 and (mode=='always' or mode=='dependency' and (not v[i]['fresh'] or v[i]['report']=='NONE')):
                origin=p[i]['actions']['K']
                same=origin['built_from']==origin['rtl']
                evidence[i]='Dependency audit: netlist '+('built from current RTL.' if same else 'built from different RTL.')+' Recheck: '+z[i]['check']+'.'
            requests.append([{k:v[i][k] for k in ('spec','design','stage','report','fresh')},partial[i],evidence.get(i,'')])
        responses=send(proc,dict(step=j,requests=requests))
        assert len(responses)==len(ids)
        for i,r in zip(ids,responses):
            assert r['out']==max(r['logits'],key=r['logits'].get)
            partial[i].append(r['out'])
            calls[i].append(r)
            if j==0:partial[i].append(z[i]['check'])
            if j==2:partial[i].append(z[i]['actions'][r['out']]['obs'])
    for i in ids:
        t0,check,t1,a,obs,end=partial[i]
        cost=(1+int(i in evidence))*z[i]['seconds']+z[i]['actions'][a]['seconds']
        yield event(i,key,paths[i],z[i],p[i],t0,t1,a,end,calls[i],load,2+int(a!='K')+int(i in evidence),cost,True,check=check,obs=obs,extra=evidence.get(i,''))
def run():
    l=verify()
    m=read(MATRIX)
    assert h(LOCK)==m['protocol'] and h(MAP)==m['map_sha'] and h('judge/commit.json')==m['commit']
    for k,d in m['files'].items():assert h(k)==d,k
    folder=P('control/anonymous')
    assert sorted(p.name for p in folder.iterdir())==sorted(m['checkpoint_files'])
    assert all(sorted(b)==sorted(m['checkpoint_files']) for b in m['schedule'])
    for c,d in m['checkpoint_files'].items():assert h(folder/c)==d
    subprocess.run([sys.executable,'judge/seal.py'],check=True)
    vis,z,p=[index('blind/'+k+'.jsonl') for k in ('visible','tools','physical')]
    assert len(vis)==m['n'] and set(vis)==set(z)==set(p)
    rng=random.Random(m['shuffle'])
    # Trusted scheduler uses only sealed pair IDs for separating siblings.
    siblings={}
    for row in lines('eval/groups.jsonl'):
        siblings.setdefault((row['project'],row['pair']),[]).append(row['id'])
    pairs=[sorted(v) for _,v in sorted(siblings.items())]
    assert len(pairs)==60 and all(len(x)==2 for x in pairs)
    for pair in pairs:rng.shuffle(pair)
    rng.shuffle(pairs)
    ids=[pair[k] for k in (0,1) for pair in pairs]
    assert sorted(ids)==sorted(vis)
    assert all(abs(ids.index(x)-ids.index(y))==60 for x,y in pairs)
    paths={i:f'{rng.getrandbits(96):024x}' for i in ids}
    mapping=read(MAP)
    with (R/'events.jsonl').open('x',buffering=1) as out:
        for name in AUX:
            for i in ids:
                v=vis[i]
                t0,t1,a,end,check=rule(v,z[i],name,paths[i])
                cost=check*z[i]['seconds']+(z[i]['actions'][a]['seconds'] if a!='K' else 0)
                rec=event(i,name,paths[i],z[i],p[i],t0,t1,a,end,[],0,int(check)+2*int(a!='K'),cost,check or a!='K' or v['fresh'] and v['report']!='NONE')
                out.write(enc(rec)+'\n')
        with worker(folder) as (proc,cold):
            for j,order in enumerate(m['schedule']):
                for c in order:
                    started=time.monotonic()
                    load=send(proc,dict(activate=c))['load']
                    mode={'W0+dependency':'dependency','W0+verify':'always'}.get(mapping[c]['arm'],'none')
                    for off in range(j*24,(j+1)*24,8):
                        for rec in block(proc,c,ids[off:off+8],vis,z,p,paths,cold+load,mode):
                            out.write(enc(rec)+'\n')
                        out.flush()
                    os.fsync(out.fileno())
                    print('sealed block',j,c,round(time.monotonic()-started,2),flush=True)
    put(R/'predictions.sealed.json',dict(sha256=h(R/'events.jsonl'),matrix=h(MATRIX),time=time.time(),cold=cold))
    score()
def score():
    assert read(R/'predictions.sealed.json')['sha256']==h(R/'events.jsonl')
    acceptance=index('blind/accepted.jsonl')
    phys=index('blind/physical.jsonl')
    truth=index('blind/truth.jsonl')
    preds=lines(R/'events.jsonl')
    m=read(MATRIX)
    assert Counter((x['id'],x['code']) for x in preds)==Counter((i,c) for i in truth for c in list(m['checkpoint_files'])+AUX)
    def resolve(x):
        i,a=x['id'],x['action']
        assert x['final_sha']==phys[i]['actions'][a]['sha']
        ok=acceptance[i]['ok']
        assert truth[i]['fact']==ok['K'] and any(ok.values())
        return dict(id=i,code=x['code'],ok=ok[a],status='decided',delivery=x['submitted'] and ok[a],sha=x['final_sha'])
    write(R/'judge.jsonl',map(resolve,preds))
    put(R/'unblind.json',read(MAP))
    put(R/'complete.json',dict(count=len(preds),events=h(R/'events.jsonl'),judge=h(R/'judge.jsonl'),mapping=h(R/'unblind.json')))
