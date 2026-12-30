"""Private, local archive and independent extraction receipt. No model or network calls."""
import tarfile,hashlib,gzip,re,tempfile,subprocess,datetime,time,os,sys,shutil
from pathlib import Path as P
from concurrent.futures import ThreadPoolExecutor
from .gate import read,put,h,lines,index,atomic
from .lock import RUN
BASE=P('release')
NAME=RUN+'-b02'
TAR=BASE/(NAME+'.tar')
def digest(p):
    d=hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(4<<20),b''):d.update(b)
    return d.hexdigest()
def paths():
    for p in sorted(P('.').rglob('*')):
        if p.parts[0]=='release' or p.parts[0]=='src' and p.parts[1:2]!=('phase2a',):continue
        if '__pycache__' in p.parts or p.suffix in ('.pyc','.lockfile') or p.name in ('.lock','queue.pid'):continue
        if p.parts[:2]==('control','anonymous'):continue # duplicates of adapters, not part of reconstruction
        if p.is_symlink():raise ValueError(p)
        if p.is_file():yield p
def scan(names=None,stage=P(".")):
    # No credentials, network context, private trace transcripts, or local model base shards.
    patterns=[rb'-----BEGIN [A-Z ]*PRIVATE KEY-----',rb'(?:gh[pousr]_|hf_|sk-)[a-zA-Z0-9_-]{28,}',rb'(?i)authorization:\s*bearer\s+[a-zA-Z0-9._-]{12,}',rb'(?i)(?:api[_-]?key|password|access_token)\s*=\s*["\x27]?[^"\x27\s]{10,}',rb'(?s)<think[>].+?</think>']
    flags=[]
    count=0
    for p in paths() if names is None else names:
        count+=1
        if p.suffix in ['.safetensors','.pem','.key'] or p.name=='.env':flags.append(str(p));continue
        if p.suffix=='.pt':
            assert p.parts[0]=='train' and p.name.startswith(('probe.','checkpoint-','adapter.'))
            continue
        if p.suffix=='.gz':
            try:text=gzip.open(stage/p).read()
            except gzip.BadGzipFile:raise ValueError(p)
        else:text=(stage/p).read_bytes()
        for k,pattern in enumerate(patterns):
            if re.search(pattern,text):flags.append((str(p),k))
    print('Scanned',count,'files; flags',flags[:12],flush=True)
    assert not flags
    return count
def pack():
    BASE.mkdir(exist_ok=True)
    if TAR.exists():
        assert digest(TAR)==(BASE/'SHA256SUMS').read_text().split()[0]
        return
    for p in ['reports/REPORT.md','reports/STATUS.json','reports/DECISION.md','reports/COSTS.csv','reports/RESULTS.csv','reports/REPRODUCE.md','audit/final.md','eval/complete.json']:
        assert P(p).is_file(),p
    start=time.time()
    names=list(paths())
    manifest=BASE/'CONTENTS.sha256'
    tmp=TAR.with_suffix('.partial')
    with tempfile.TemporaryDirectory(prefix='p2a-stage-',dir='/tmp') as work:
        stage=P(work)
        def copy(p):
            # Parallelize only local file I/O. Freeze a single private input for scan, hashing and tar.
            src=p.stat()
            assert not p.is_symlink()
            dst=stage/p
            dst.parent.mkdir(exist_ok=True,parents=True)
            shutil.copy2(p,dst)
            now=p.stat()
            assert (src.st_ino,src.st_size,src.st_mtime_ns)==(now.st_ino,dst.stat().st_size,now.st_mtime_ns)
            return digest(dst)
        with ThreadPoolExecutor(max_workers=8) as pool:
            hashes=dict(zip(names,pool.map(copy,names)))
        print('staged',len(hashes),flush=True)
        n=scan(names,stage)
        atomic(manifest,''.join(f'{s}  {k}\n' for k,s in hashes.items()))
        with tarfile.open(tmp,'x',dereference=True) as ar:
            for p in names:ar.add(stage/p,arcname=str(p),recursive=False)
            ar.add(manifest,arcname='CONTENTS.sha256')
    os.replace(tmp,TAR)
    checksum=digest(TAR)
    atomic(BASE/'SHA256SUMS',checksum+'  '+TAR.name+'\n'+digest(manifest)+'  '+manifest.name+'\n')
    put(BASE/'pack.json',dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),seconds=time.time()-start,files=n,secret_scan_flags=0,bytes=TAR.stat().st_size,sha256=checksum))
    print('archive',checksum,TAR.stat().st_size,flush=True)
def replay(root):
    # Invoked inside an offline, freshly extracted tree.
    from .stats import dump_stats
    out=root/'_check'
    out.mkdir()
    def run(tag,cmd):
        with open(out/(tag+'.log'),'w') as f:subprocess.run(cmd,check=True,stdout=f,stderr=subprocess.STDOUT)
    run('kit',['sha256sum','-c','SHA256SUMS'])
    run('preflight',['python3','-B','-m','phase2a','preflight','--run',str(root)])
    run('train',['python3','-B','tools/audit_steps.py','train/steps.jsonl'])
    run('seal',['python3','-B','judge/seal.py'])
    run('data',['python3','-B','data/audit.py'])
    dump_stats(out)
    run('cost',['python3','-B','-m','phase2a.cost',str(out)])
    run('review-cost',['python3','-B','control/supplemental_costs.py'])
    run('bootstrap',['python3','-B','control/bootstrap_check.py'])
    run('review-seal',['sha256sum','-c','audit/final/seal.sha256'])
    for f in ['RESULTS.csv','metrics.json','COSTS.csv','weights.jsonl']:assert h(out/f)==h(P('reports')/f),f
    assert h(out/'bootstrap.log')==h('reports/bootstrap_check.json')
    assert h(out/'review-cost.log')==h('reports/REVIEW_COSTS.csv')
    run('teacher',['python3','-B','-m','teacher.probe','score'])
    run('verify',['python3','-B','-m','phase2a','reload-check','--run',str(root)])
    aid=P('data/train.ids').read_text().splitlines()[0]
    bid=next(i for i,x in index('blind/truth.jsonl').items() if x['split']=='blind')
    for k,cmd in [
      ('replay-A',['data/replay.py','--id',aid,'--out',str(out/'pair-A')]),
      ('replay-B',['blind/replay.py',str(out/'pair-B'),'--id',bid]),
      ('check-A',['judge/check.py','A',str(out/'sat-A'),'--id',aid]),
      ('check-B',['judge/check.py','B',str(out/'sat-B'),'--id',bid])]:
        run(k,['python3','-B',*cmd])
    for f,g in [('sat-A','judge'),('sat-B','blind')]:
        res=index(out/f/'accepted.jsonl')
        gold=index(P(g)/'accepted.jsonl')
        assert res and all(x['ok']==gold[i]['ok'] for i,x in res.items())
    run('timing',['bash','timing/replay.sh','unpacked_replica'])
    put(out/'receipt.json',dict(results=h(out/'RESULTS.csv'),metrics=h(out/'metrics.json'),teacher={s:h('teacher/'+s+'/summary.json') for s in ['W0','W2']},sample_A=aid,sample_B=bid,logs={p.name:h(p) for p in out.glob('*.log')}))
def unpack(dest=None):
    start=time.time()
    checks={k:v for v,k in [s.split('  ',1) for s in (BASE/'SHA256SUMS').read_text().splitlines()]}
    for name,expected in checks.items():assert digest(BASE/name)==expected
    root=P(dest).resolve() if dest else BASE.resolve()/('verify-'+str(time.time_ns()))
    assert not root.exists()
    root.mkdir(mode=0o700,parents=True)
    print('extracting',root,flush=True)
    with tarfile.open(TAR) as ar:
        seen=set()
        for entry in ar:
            assert entry.isfile() and not P(entry.name).is_absolute() and '..' not in P(entry.name).parts and entry.name not in seen
            seen.add(entry.name)
            ar.extract(entry,root)
    assert h(root/'CONTENTS.sha256')==checks['CONTENTS.sha256']
    hashes={k:v for v,k in [s.split('  ',1) for s in (root/'CONTENTS.sha256').read_text().splitlines()]}
    assert set(hashes)==seen-{'CONTENTS.sha256'}
    for k,s in hashes.items():assert digest(root/k)==s,k
    print('all digests OK',len(hashes),flush=True)
    # Yosys resolves /proc/self/exe. Use a fresh network namespace with normal procfs.
    cad='/tmp/eda-five.vnUzDg9U/tools/oss-cad-suite'
    env=dict(PATH=cad+'/bin:/usr/bin:/bin',LC_ALL='C.UTF-8',HOME='/tmp',PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=str(root/'src')+':'+str(root),OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
    cmd=['/usr/bin/unshare','-Urn','/usr/bin/python3','-B','-c',
         'from phase2a.release import replay,P; import socket; assert [x[1] for x in socket.if_nameindex()]==["lo"]; replay(P.cwd())']
    subprocess.run(cmd,check=True,env=env,cwd=root)
    receipt=read(root/'_check/receipt.json')
    for k,s in hashes.items():assert digest(root/k)==s,k
    put(BASE/(root.name+'.json'),dict(archive=checks[TAR.name],files=len(hashes),utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),seconds=time.time()-start,checks=receipt,verified=True))
    print('offline verification OK',root.name,flush=True)
