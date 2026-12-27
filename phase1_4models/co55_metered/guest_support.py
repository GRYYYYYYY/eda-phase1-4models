"""Appended to the existing guest checkpoint module. No network and no host access."""
import re

# Preserve incremental temporary workspace under the runner's private recovery root.
# File names and content are untrusted. No solver-controlled symlink is followed.
TEMP_SCAN = r"""
import base64, json, hashlib, os, stat, re
from pathlib import Path
assert os.getuid()==2000 and os.getcwd()=='/app'
previous = %r
index,changed,skipped={}, {}, []
total = 0
for root, dirs, files in os.walk('/tmp',followlinks=False):
    dirs[:]=[s for s in dirs if re.fullmatch('[A-Za-z0-9_][A-Za-z0-9_.-]*',s) and len(root.split('/'))<6
             and not (Path(root)/s).is_symlink() and (Path(root)/s).stat().st_uid==2000]
    for f in files:
        if not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]*\.(?:py|tcl|v|vh|sv|svh|sdc|constr|log|rpt|odb|gds|def|lef|spef|vsrc|volt|sp|txt|json|sh|csv|lib|sdf|hex|mem)',f): continue
        p=Path(root)/f
        key=str(p)[1:]
        if len(key)>240 or p.is_symlink() or p.resolve()!=p: continue
        try:
            a=p.lstat()
            if not stat.S_ISREG(a.st_mode) or a.st_uid!=2000: continue
            ident=[a.st_ino,a.st_size,a.st_mtime_ns,a.st_ctime_ns]
            if previous.get(key,[None])[0]==ident:
                index[key]=previous[key]
                continue
            if a.st_size+total>67108864 or len(index)>2048:
                skipped.append(key)
                continue
            with os.fdopen(os.open(p, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as fp:
                b=fp.read(a.st_size+1)
                z=os.fstat(fp.fileno())
            if len(b)!=a.st_size or ident!=[z.st_ino,z.st_size,z.st_mtime_ns,z.st_ctime_ns]:
                skipped.append(key)
                continue
            h=hashlib.sha256(b).hexdigest()
            index[key]=[ident,h]
            if previous.get(key,[None,None])[1]!=h:
                changed[h]=base64.b64encode(b).decode()
                total+=len(b)
        except OSError:
            skipped.append(key)
print(json.dumps(dict(index=index,changed=changed,skipped=skipped)))
"""

async def capture_tmp(env,p,directory,n,timeout):
    temp=directory/'temporary'
    temp.mkdir(mode=0o700,exist_ok=True)
    cache=temp/'latest.json'
    if cache.exists():
        old=json.loads(cache.read_bytes())['index']
    else:
        old={k:[None,v] for k,v in json.loads((p/'restored.json').read_bytes())['temporary'].items()}
    cmd=shlex.join(['/usr/bin/python3','-I','-c',TEMP_SCAN % old])
    result=await env.exec(command=cmd,cwd='/app',user='ic_atlas',timeout_sec=timeout)
    if result.return_code:
        raise RuntimeError('temporary_capture')
    record=json.loads(result.stdout)
    for key,raw in record.pop('changed').items():
        data=base64.b64decode(raw,validate=True)
        if digest(data)!=key:
            raise ValueError('temporary_digest')
        path=temp/key
        if not path.exists():
            atomic(path,data)
        if digest(path.read_bytes())!=key:
            raise ValueError('temporary_persistence')
    record.update(tool=n,training_use='evaluation_only')
    blob=encode(record)
    atomic(temp/('%d.json'%n),blob)
    atomic(cache,blob)
    return digest(blob),{k:v[1] for k,v in record['index'].items()},len(record['skipped'])


def status(command,rc,stdout,stderr):
    text=stderr+'\n'+stdout
    names = ('iverilog','yosys','vvp','openroad','python3','klayout','ic_atlas_checkpoint','gds','route','sta','sleep')
    signals = {
        'import_error': r'ModuleNotFoundError|ImportError:',
        'missing_file': r'No such file or directory',
        'not_found': r'command not found',
        'permission': r'Permission denied',
        'python_error': r'Traceback \(most recent call last\)',
        'eda_error': r'\[ERROR [A-Z]{2,6}-\d+\]',
        'timeout': r'(?i)timed? ?out|timeout expired',
        'simulation_pass': r'ALL TESTS PASSED',
        'timing_violated':r'slack \(VIOLATED\)',
        'timing_met':r'slack \(MET\)',
        'killed':r'Killed|OOMKilled',
    }
    flags=sorted(k for k,v in signals.items() if re.search(v,text))
    kinds=[x for x in names if x in command.lower()]
    errors=[v for v in flags if v not in ('simulation_pass','timing_met','timing_violated')]
    key=digest(encode([rc,kinds,errors or digest(command.encode())]))
    return dict(exit=rc,kinds=kinds,signals=flags,command_hash=digest(command.encode()),
                failure_key=key,result_hash=digest(text.encode()))


async def checkpoint(env,p,start,n,command,rc,stdout,stderr,limit):
    directory=p/'recovery'
    directory.mkdir(exist_ok=True,mode=0o700)
    state=status(command,rc,stdout,stderr)
    marker=directory/'pending.json'
    meta=json.loads((p/'start.json').read_bytes())
    identity={k:meta[k] for k in ('run_id','route','attempt','input_sha256','canonical_model','effort','commit')}
    if identity['attempt']!=p.name or identity['route']!='CO55':
        raise ValueError('trial')
    isolation=json.loads((p/'trial/isolation.json').read_bytes())
    identity.update(image=isolation['actual_image_id'],context=isolation['context_sha256'])
    retries=0
    while True:
        sha=None
        try:
            remaining=max(1,int(limit-(time.monotonic()-start)))
            cmd=shlex.join(['/usr/bin/python3','-I','-c',CAPTURE])
            result=await env.exec(command=cmd,cwd='/app',user='ic_atlas',timeout_sec=remaining)
            if result.return_code: raise RuntimeError('capture')
            files={k:base64.b64decode(v,validate=True) for k,v in json.loads(result.stdout).items()}
            if 'constraint.sdc' not in files: raise ValueError('incomplete capture')
            tmpsha,tmp,skipped=await capture_tmp(env,p,directory,n,remaining)
            useful={k:digest(v) for k,v in files.items() if not k.endswith(('.log','.rpt','.txt'))}
            useful.update({k:v for k,v in tmp.items() if not k.endswith(('.log','.rpt','.txt'))})
            state.update(temporary=tmpsha,skipped=skipped,design=digest(encode(useful)),
                         members=len(files),temp_count=len(tmp),retried=retries,
                         odb=sum(k.endswith('.odb') for k in files),gds=sum(k.endswith('.gds') for k in files))
            progress=dict(completed_tools=n,elapsed=time.monotonic()-start,native_session=False,
                          tools_sha256=digest((p/'private-tools.jsonl').read_bytes()),outcome=state)
            sha=save(directory,identity,progress,files)
            if digest((directory/(sha+'.point')).read_bytes())!=sha: raise ValueError('readback')
        except Exception as exc:
            sha=None
            retries+=1
            atomic(directory/('error-%d-%d.json'%(n,retries)),encode(dict(error=type(exc).__name__)))
        atomic(marker,encode(dict(op='boundary',attempt=p.name,tool=n,point=sha,outcome=state)))
        while marker.exists():
            await asyncio.sleep(.2)
        if sha: return
        # Only repeat the read-only backup, never the command or the model request.
        await asyncio.sleep(min(30,2**min(retries,5)))
