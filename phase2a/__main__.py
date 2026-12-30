"""Local sealed run entry points. No new implicit attempts or evaluation resets."""
import argparse,sys,os,subprocess,fcntl,datetime
from pathlib import Path as P
from .gate import h,read,put,index,write,lines,gate,enc
from .lock import verify,LOCK,RUN
def call(*cmd):
    print('>',*cmd,flush=True)
    return subprocess.run(cmd,check=True)
def job(tag,*cmd):
    if P('control/log/'+tag+'.log').exists():raise SystemExit('Attempt exists. Inspect jobs.tsv and resume with a valid receipt.')
    call('control/job',tag,*cmd)
def score():
    refs=index('judge/accepted.jsonl')
    rows=lines('control/probes.jsonl')
    tools=index('control/probe_actions.jsonl')
    for arm in ('W0','W2'):
        root=P('teacher')/arm
        assert read(root/'frozen.json')['status']=='FROZEN'
        for file in root.glob('*.rollouts.jsonl'):
            for r in lines(file):
                if r['tool']:assert r['tool']['sha']==tools[r['id']]['actions'][r['action']]['sha']
    put('control/probe-seals.json',{s:h('teacher/'+s+'/frozen.json') for s in ('W0','W2')})
    write('control/probe_ok.jsonl',[refs[r['id']] for r in rows])
    call('control/clean','python','-m','teacher.probe','score')
def main():
    p=argparse.ArgumentParser()
    p.add_argument('operation',choices='preflight build audit-data plan baseline probe train reload-check resume freeze-eval evaluate summarize archive verify-archive self-test score-probes'.split())
    p.add_argument('--run',type=P,required=True)
    p.add_argument('--arm',choices=['W0','W1','W2','W2-U'])
    p.add_argument('--student',choices=['W0','W2'])
    p.add_argument('--seed',type=int,choices=[17,29,43])
    p.add_argument('--split',choices=['blind'])
    p.add_argument('--out',type=P)
    a=p.parse_args()
    assert a.run.is_absolute()
    os.chdir(a.run)
    assert P('control/card').read_text().startswith('run_id='+RUN)
    sys.path.insert(0,str(P.cwd()))
    op=a.operation
    if op=='self-test':
        call('python3','-B','-m','unittest','discover','-s','tools','-p','test_audit_steps.py')
        call('python3','-B','-m','unittest','train.test_fit','teacher.test_probe')
        return
    if op in ('archive','verify-archive'):
        from .release import pack,unpack
        return pack() if op=='archive' else unpack(a.out)
    if op=='preflight':
        call('sha256sum','-c','SHA256SUMS')
        l=read(LOCK)
        for k,d in l['files'].items():assert h(k)==d,k
        print(l['batch'],l['models'],l['limits'])
        return
    if op=='build':
        if a.out:return call('python3','data/replay.py','--all','--out',a.out)
        return call('python3','data/audit.py')
    if op=='audit-data':
        gate()
        assert read('judge/similarity.json')['above_threshold']==0
        return
    if op=='summarize':
        from .stats import dump_stats
        dump_stats(a.out or P('reports'))
        return
    if op=='score-probes':return score()
    if op=='plan':
        if not P('train/plan.json').exists():job('plan','control/fit','plan')
        if not P('teacher/plan.json').exists():job('probe_plan','control/probejob','plan')
        print(h('train/plan.json'),h('teacher/plan.json'))
        return
    if op=='baseline':
        assert a.arm=='W0'
        if not P('control/dev/dev.json').exists():job('dev','control/devjob')
        print(read('control/dev/dev.json'))
        return
    if op in ['train','resume','probe','reload-check']:
        if op in ('train','resume'):
            assert a.arm in ['W1','W2','W2-U'] and a.seed
            f=P('train')/a.arm/str(a.seed)
            if (f/'summary.json').exists():
                assert h(f/'adapter.pt')==read(f/'summary.json')['adapter_file_sha256']
                print(h(f/'summary.json'))
                return
        if op=='probe':
            assert a.student
            receipt=P('teacher')/a.student/'frozen.json'
            if receipt.exists():
                print(h(receipt))
                return
        if op=='reload-check':
            for k in read(LOCK)['arms']:
                for s in read(LOCK)['seeds']:
                    base=P('train')/k/str(s)
                    assert read(base/'reload.json')['reloaded_sha256']==read(base/'summary.json')['final_sha256']
            return call('python3','-B','tools/audit_steps.py','train/steps.jsonl')
        verify()
        with open('control/lock/queue','a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if op=='probe':
                assert not receipt.parent.exists()
                return job('probe_'+a.student,'control/probejob.b02',a.student)
            assert (f/'start.json').exists()==(op=='resume')
            job(('b02_' if op=='train' else 'resume_')+a.arm+'_'+str(a.seed),'control/fit',op,a.arm,str(a.seed))
            return job('reload_'+a.arm+'_'+str(a.seed),'control/fit','reload',a.arm,str(a.seed))
    if op in ('freeze-eval','evaluate'):
        from .trial import freeze,run
        if op=='freeze-eval':
            if P('control/eval.lock.json').exists():
                print(h('control/eval.lock.json'))
                return
            return freeze()
        assert a.split=='blind'
        if P('eval/complete.json').exists():
            print(read('eval/complete.json'))
            return
        assert os.getenv('P2A_OWNER')=='B' and read('control/B-ticket.json')['matrix']==h('control/eval.lock.json')
        return run()
if __name__=='__main__':main()
