from pathlib import Path as P
import hashlib,json,os,collections
def enc(x):
    return json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False)
def sha(b):
    return hashlib.sha256(b).hexdigest()
def h(p):
    return sha(P(p).read_bytes())
def atomic(p,b):
    p=P(p)
    if isinstance(b,str): b=b.encode()
    if p.exists():
        assert p.read_bytes()==b,('drift',p)
        return
    tmp=p.with_suffix(p.suffix+'.part')
    with tmp.open('xb') as f:f.write(b)
    os.replace(tmp,p)
def put(p,x):
    atomic(p,enc(x)+'\n')
def write(p,x):
    atomic(p,''.join(enc(v)+'\n' for v in x))
def read(p):
    return json.loads(P(p).read_bytes())
def lines(p):
    return [json.loads(v) for v in P(p).read_bytes().splitlines()]
def index(p,key='id'):
    rs=lines(p)
    d={x[key]:x for x in rs}
    assert len(d)==len(rs)
    return d
def rowcheck(v,t,z,l,q,r,ok):
    assert l['run_id']=='P2A-1230-1958' and l['source_id']==r['source_id'] and l['revision']==r['revision']
    assert l['project']==t['project']==q['project'] and l['split']==t['split']
    assert l['pair']==t['pair'] and l['parent']==t['parent']
    assert r['eval_ok'] and l['eval_ok'] and l['license_evidence']=='SOURCES.md'
    if t['split'] in ['train','donor']: assert l['train_ok'] and r['train_ok']
    else: assert not l['train_ok']
    if t['split']=='probe':assert l['send_to_teacher_ok'] and r['send_to_teacher_ok']
    assert set(v)==set('id spec design stage report fresh'.split())
    for k,rec in [('visible',v),('truth',t),('tools',z)]:
        assert sha(enc(rec).encode())==l[k+'_sha256'],('content',k)
    assert t['repairable'] and ok[t['witness']] and t['fact']==ok['K'] and t['current']==z['actions']['K']['sha']
    assert set(ok)==set(q['actions'])==set(z['actions'])==set('KB0123')
    for k,a in z['actions'].items():
        phys=q['actions'][k]
        assert a['sha']==phys['sha']==sha(' '.join(phys[x] for x in ('rtl','net','built_from')).encode())
        assert a['obs'].split()[0]==('PASS' if ok[k] else 'FAIL') and a['seconds']>0
def gate(checkonly=False):
    tables=[index('data/'+k+'.jsonl') for k in ('visible','truth','tools','lineage','physical','tb')]
    src=index('data/rights.jsonl','component')
    jud=index('judge/accepted.jsonl') if not checkonly else None
    assert all(len(d)==248 and set(d)==set(tables[0]) for d in tables)
    if jud: assert set(jud)==set(tables[0])
    admitted,probes=[],[]
    objects=set()
    seen=set()
    group={}
    for i in sorted(tables[0]):
        v,t,z,l,q,b=(d[i] for d in tables)
        ok=jud[i]['ok'] if jud else {k:a['obs'].startswith('PASS') for k,a in z['actions'].items()}
        r=src[t['project']]
        rowcheck(v,t,z,l,q,r,ok)
        for a in q['actions'].values():
            for k in ['rtl','net','built_from']:objects.add(a[k])
        assert group.setdefault(t['parent'],t['pair'])==t['pair']
        row=dict(id=i,visible=v,truth=t,tools=z,rights=True,replayed=True)
        split=t['split']
        if split in ['train','donor','dev']:
            admitted.append(dict(row,ok=ok))
        if split=='probe':
            a=q['actions']['K']
            files={name:'data/objects/'+a[k]+'.v' for name,k in zip(['src.v','gate.v','source.v'],['rtl','net','built_from'])}
            files['tb.v']=b['path']
            assert all(P(x).is_file() for x in files.values())
            probes.append(dict(row,files=files,truth=dict({key:t[key] for key in ("id","split","project","parent")},deliverable=True),tools={key:z[key] for key in ("id","check","seconds")}))
        if split!='diag':
            assert v['id'] not in seen
            seen.add(i)
    assert len(group)==124 and len(probes)==64 and len(admitted)==144
    for obj in objects:assert h('data/objects/'+obj+'.v')==obj
    print(len(group),'parents',len(objects),'objects',len(admitted),'candidate rows including dev')
    if checkonly:return
    write('control/admitted.jsonl',admitted)
    write('control/probes.jsonl',probes)
    write("control/probe_actions.jsonl",[dict(id=x["id"],actions=tables[2][x["id"]]["actions"]) for x in probes])
    name='Qwen2.5-3B-Instruct'
    d=P('/tmp/p2a-home/models')/name
    put('control/bindings.json',dict(admitted_sha256=h('control/admitted.jsonl'),base_sha256=h('control/'+name+'.sha256'),tokenizer_sha256=h(d/'tokenizer.json'),template_sha256=sha(read(d/'tokenizer_config.json')['chat_template'].encode()),renderer=h('src/phase2a/engine.py')))
    print('dual acceptance complete')
if __name__=='__main__':
    import sys
    gate('check' in sys.argv)
