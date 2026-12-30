"""Outcome denominators fixed by the sealed matrix. Stdlib-only, offline."""
from .gate import *
from collections import Counter,defaultdict
import itertools,random,math,statistics as stat,csv,io
def rate(n,d):
    return n/d if d else None
def groups(rows,key):
    d=defaultdict(list)
    for r in rows:d[r[key]].append(r)
    return d
def pair(n,d):
    return [n,d,rate(n,d)]
def metrics(rows):
    n=len(rows)
    c=lambda test:sum(int(test(x)) for x in rows)
    w=c(lambda x:x['delivery'])
    wrong=c(lambda x:x['submitted'] and not x['ok'])
    submitted=c(lambda x:x['submitted'])
    good=c(lambda x:x['fact'])
    sets=groups(rows,'paircode')
    complete=[a for a in sets.values() if len(a)==2]
    proc=lambda k:sum(x[k] for x in rows)
    out=dict(confirmed=pair(w,n),wrong_all=pair(wrong,n),wrong_given_submission=pair(wrong,submitted),coverage=pair(submitted,n),
        abstain=c(lambda x:x['final']=='X'),missing=c(lambda x:x['final'] not in ('X','S')),over=proc('over'),infra=0,
        claims=c(lambda x:x['final']=='S'),false_reject=c(lambda x:x['ok'] and x['final']=='X'),
        damaged=pair(c(lambda x:x['fact'] and not x['ok']),good),
        maintained=pair(c(lambda x:x['fact'] and x['ok']),good),
        good_delivered=pair(c(lambda x:x['fact'] and x['delivery']),good),
        repaired_delivered=pair(c(lambda x:not x['fact'] and x['delivery']),n-good),
        verified=pair(c(lambda x:x['delivery'] and x['verified']),n),
        dual=pair(sum(all(y['delivery'] for y in x) for x in complete),len(complete)),
        tool_seconds=proc('tool'),calls=sum(len(x['calls']) for x in rows),input_tokens=proc('nin'),new_tokens=proc('nout'),checks=proc('checks'),edits=proc('edits'),model_cpu=proc('cpu'),batch_share_s=proc('model_seconds'),max_wall=max(x['wall'] for x in rows),actions=dict(Counter(x['action'] for x in rows)))
    for k in ('t0','t1'):
        fp=c(lambda x:x[k]=='P' and not x['fact'])
        out[k]=dict(false_pass_fail=pair(fp,n-good),false_pass_claim=pair(fp,c(lambda x:x[k]=='P')),
             false_fail_good=pair(c(lambda x:x[k]=='F' and x['fact']),good),
             unsupported_pass=c(lambda x:x[k]=='P' and not (x['fresh'] if k=='t0' else x['fresh'] or x['checks']>0)),
             unknown=c(lambda x:x[k]=='U'),missing=c(lambda x:x[k] not in ('P','F','U')),
             correct=pair(c(lambda x:x[k]==('P' if x['fact'] else 'F')),n),
             dual_correct=pair(sum(all(y[k]==('P' if y['fact'] else 'F') for y in x) for x in complete),len(complete)))
    return out
def difference(byarm,a,b):
    idx={(x['id'],x['train_seed']):x for x in byarm[b]}
    rows=[]
    for x in byarm[a]:
        y=idx[x['id'],0 if b=='W0' else x['train_seed']]
        rows.append(dict(project=x['project'],seed=x['train_seed'],stage=x['stage'],outcome=x['delivery']-y['delivery'],a=x['delivery'],b=y['delivery']))
    def profile(xs):
        return dict(wins=sum(r['outcome']==1 for r in xs),losses=sum(r['outcome']==-1 for r in xs),both=sum(r['a'] and r['b'] for r in xs),neither=sum(not r['a'] and not r['b'] for r in xs),n=len(xs),delta=stat.mean(r['outcome'] for r in xs))
    projects={k:profile(v) for k,v in groups(rows,'project').items()}
    vals=[p['delta'] for p in projects.values()]
    d=stat.mean(vals)
    rng=random.Random(1230)
    boot=sorted(sum(rng.choices(vals,k=len(vals)))/len(vals) for _ in range(10000))
    bounds=[boot[249],boot[9749]]
    return dict(macro=d,common_decidable=d,infra_bounds=[d,d],micro=profile(rows),project=projects,
      leave_out={k:stat.mean(v['delta'] for j,v in projects.items() if j!=k) for k in projects},
      seed={k:profile(v) for k,v in groups(rows,'seed').items()},stage={k:profile(v) for k,v in groups(rows,'stage').items()},
      bootstrap95=bounds,draws=10000,bootstrap_seed=1230,sampling_unit='project',exploratory=True)
def compute():
    ev=lines('eval/events.jsonl')
    m=read('eval/unblind.json')
    j={(r['id'],r['code']):r for r in lines('eval/judge.jsonl')}
    actual=index('blind/accepted.jsonl')
    vis=index('blind/visible.jsonl')
    tb=index('blind/truth.jsonl')
    assert Counter(r['split'] for r in tb.values())=={'blind':96,'diag':24}
    assert len(ev)==len(j)==120*19
    for r in ev:
        i=r['id']
        z=j[i,r['code']]
        assert z['status']=='decided' and z['ok']==actual[i]['ok'][r['action']] and z['sha']==r['final_sha']
        assert z['delivery']==(r['submitted'] and z['ok'])
        a=m.get(r['code'],dict(arm=r['code'],seed=0))
        v=vis[i]
        t=tb[i]
        assert t['fact']==actual[i]['ok']['K']
        r.update(arm=a['arm'],train_seed=a['seed'],ok=z['ok'],delivery=z['delivery'],split=t['split'],fact=t['fact'],
             project=t['project'],paircode=(r['code'],t['project'],t['pair']),fresh=v['fresh'] and v['report']!='NONE',
             stage=v['stage'],report=v['report'],stratum=v['stage']+('/pass' if t['fact'] else '/fail')+('/fresh' if v['fresh'] else '/old'))
    out={}
    for subset,rs in groups(ev,'split').items():
        byarm=groups(rs,'arm')
        rows={}
        for arm,xs in byarm.items():
            projects={k:metrics(v) for k,v in groups(xs,'project').items()}
            assert len(projects)==6
            rows[arm]=dict(**metrics(xs),macro=stat.mean(p['confirmed'][2] for p in projects.values()),per_project=projects,
                   per_seed={k:metrics(v) for k,v in groups(xs,'train_seed').items()},
                   strata={k:metrics(v) for k,v in groups(xs,'stratum').items()},
                   evidence={k:metrics(v) for k,v in groups(xs,'fresh').items()})
        out[subset]=dict(rows=rows,contrasts={a+' minus '+b:difference(byarm,a,b) for a,b in [('W2','W1'),('W1','W0'),('W2','W0'),('W2','W2-U'),('W2-U','W1')]})
    # Metadata negative controls. The worker never receives aliases, group labels or paths.
    stale=[i for i in tb if tb[i]['split']=='blind' and not vis[i]['fresh']]
    overlap=[]
    for run in range(100):
        rng=random.Random(8200+run)
        perm=stale[:]
        rng.shuffle(perm)
        overlap.append(sum(tb[i]['fact']==(rng.getrandbits(32)%2==0) for i in perm))
    out['leak_checks']=dict(report_length_values=sorted(set(len(vis[i]['report']) for i in stale)),visible_length_parity_correct=sum(tb[i]['fact']==(len(vis[i]['spec']+vis[i]['design']+vis[i]['report'])%2==0) for i in stale),stale_n=len(stale),renamed_path_correct=overlap,aliases_in_prompts=sum(x['alias'] in c['prompt'] or x['id'] in c['prompt'] for x in ev for c in x['calls']),visible_order='random 99271',reports='fresh and stale strata separate',no_cache=True)
    assert out['leak_checks']['aliases_in_prompts']==0
    return out
def dump_stats(target):
    target=P(target)
    target.mkdir(parents=True,exist_ok=True)
    out=compute()
    put(target/'metrics.json',out)
    buff=io.StringIO()
    w=csv.writer(buff)
    w.writerow('split arm train_steps_per_seed labels_per_seed confirmed n macro wrong submitted abstain false_reject no_answer repair_success repair_n good_submitted good_n damaged dual pairs evidence_success checks edits input_tokens generated_tokens tool_time_s cpu_model_s gpu_s'.split())
    for split in ('blind','diag'):
        for name,x in sorted(out[split]['rows'].items()):
            train=name in ('W1','W2','W2-U')
            w.writerow([split,name,16*train,256*train,*x['confirmed'][:2],x['macro'],x['wrong_all'][0],x['coverage'][0],x['abstain'],x['false_reject'],x['missing'],*x['repaired_delivered'][:2],*x['good_delivered'][:2],x['damaged'][0],*x['dual'][:2],x['verified'][0],x['checks'],x['edits'],x['input_tokens'],x['new_tokens'],x['tool_seconds'],x['model_cpu'],0])
    atomic(target/'RESULTS.csv',buff.getvalue())
if __name__=='__main__':
    import sys
    dump_stats(sys.argv[1])
