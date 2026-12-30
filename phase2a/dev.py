"""Development gates. Only dev records are mounted, no blind paths."""
from .engine import Agent,prompts,rank_prompt,extra
from .gate import lines,put,write,P
import random,time,resource
def main():
    rows=lines('dev.jsonl')
    assert len(rows)==16
    s=Agent('W0',0)
    n=len(rows)
    answers=[['']*4 for _ in rows]
    logs=[[] for _ in rows]
    for j,codes in enumerate(['PFU','PFU','KB0123','SX']):
        req=[]
        for i,x in enumerate(rows):
            a=answers[i]
            z=x['tools']
            check=z['check'] if j>=1 else ''
            obs=z['actions'][a[2]]['obs'] if j==3 else ''
            req.append((prompts(x['visible'],a[0],check,a[1],a[2],obs)[j],codes,None,1.))
        for i,r in enumerate(s.ask(req)):
            answers[i][j]=r['out']
            logs[i].append(r)
        print('W0 stage',j,flush=True)
    out=[]
    ranks=[]
    rng=random.Random(1729)
    for i,x in enumerate(rows):
        t0,t1,a,end=answers[i]
        z=x['tools']
        v=x['visible']
        obs=z['actions'][a]
        out.append(dict(id=x['id'],arm='W0',steps=0,seed=101,calls=logs[i],t0=t0,t1=t1,action=a,final=end,check=z['check'],result=obs,valid=x['ok'][a],success=x['ok'][a] and end=='S'))
        # Separate public-policy development diagnostic, no teacher outputs enter the student.
        from data.policy import decide
        good=decide(v,z['check'])[1]
        bad=rng.choice([k for k in 'KB0123' if not x['ok'][k]])
        pair=[good,bad]
        if i%2:pair.reverse()
        ranks.append((rank_prompt(v,t0,z['check'],t1,*pair),'AB',None,1.))
    write('out/W0.jsonl',out)
    print('W0 done',len(out),flush=True)
    del s
    t=Agent('T',0)
    r=t.ask(ranks)
    for i,rec in enumerate(r):
        rec.update(id=rows[i]['id'],correct=rec['out']=='AB'[i%2])
    write('out/teacher_dev.jsonl',r)
    put('out/dev.json',dict(rows=n,submitted=sum(x['final']=='S' for x in out),pass_count=sum(x['success'] for x in out),teacher_rank=sum(x['correct'] for x in r),maxrss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss))
if __name__=='__main__':main()
