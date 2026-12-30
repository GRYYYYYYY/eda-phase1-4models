from .gate import *
import datetime,csv,io,collections
def costs(target='reports'):
    target=P(target)
    target.mkdir(exist_ok=True,parents=True)
    out=io.StringIO()
    wr=csv.writer(out)
    wr.writerow(['category','stage','measurement','count','wall_s','CPU_core_s','peak_worker_KiB','input_nonpadding','out_or_supervised','GPU_s','CNY'])
    def emit(group,job,what,n,s,cpu='NA',rss='NA',nin='NA',nout='NA'):
        wr.writerow([group,job,what,n,s,cpu,rss,nin,nout,0,0])
    def duration(a,b):
        return round((datetime.datetime.fromisoformat(b.replace('Z','+00:00'))-datetime.datetime.fromisoformat(a.replace('Z','+00:00'))).total_seconds(),3)
    ts=[]
    for row in P('control/jobs.tsv').read_text().splitlines():
        stamp,pid,tag,mode,cmd=row.split('\t')
        if mode=='BEGIN':
            ts.append(dict(start=stamp,tag=tag))
            continue
        job=ts[-1]
        assert job['tag']==tag
        job['end']=stamp
        cost=P('control/log/'+tag+'.cost').read_text().splitlines()[-1].split()
        profile=[l.split() for l in P('control/log/'+tag+'.log').read_text().splitlines() if l.startswith('worker ') and len(l.split())==6]
        rss='NA'
        cpu='NA'
        if profile:
            _,_,u,s,rss,_=profile[-1]
            cpu=float(u)+float(s)
        emit('jobs',tag,'envelope, exit '+cmd,1,float(cost[0]),cpu,rss)
    emit('other','between_serial_jobs','includes orchestration, diagnostics and setup',len(ts)-1,sum(duration(a['end'],b['start']) for a,b in zip(ts,ts[1:])))
    a=read('data/audit.a1.json')
    emit('build','A','sum of process wall times, may overlap',a['tool_counts']['simulations']+a['tool_counts']['syntheses'],a['process_wall_seconds_sum'])
    for d in ('judge/run01','blind/proof'):
        r=lines(d+'/runs.jsonl')
        emit('build',d,'cold reconstruction and bounded SAT, worker sum',len(r),sum(x['seconds'] for x in r))
    for src,label in [('blind/events.jsonl','B build parents'),('timing/revision1/events.jsonl','STA and mapping')]:
        r=lines(src)
        emit('build',label,'sum of timed operations, may overlap',len(r),sum(x['seconds'] for x in r))
    f=read('teacher/preflight/summary.json')
    emit('preflight','D restore','pre-queue',64,f['wall'],f['cpu']+f['child_cpu'])
    for r in lines('train/events.jsonl'):
        if r.get('task_id') in ('plan','smoke') and r['event']=='done':
            emit('breakdown',r['task_id'],'internal',1,r['elapsed'],r['cpu_seconds'])
    train=[]
    for a in read('control/protocol.lock.json')['arms']:
        for seed in (17,29,43):
            d=P('train')/a/str(seed)
            s=read(d/'summary.json')
            steps=lines(d/'steps.jsonl')
            r=read(d/'reload.json')
            assert len(steps)==16 and all(x['optimizer_step']==x['step']==k and x['loss_tokens']==16 and x['update_norm']>0 for k,x in enumerate(steps,1))
            assert s['final_sha256']==r['reloaded_sha256'] and r['enabled_max_abs_difference']==0 and r['disabled_equals_w0']
            emit('breakdown',a+'-'+str(seed),'updates only',16,s['train_seconds'],sum(x['cpu_seconds'] for x in steps),'NA',s['processed_tokens'],s['loss_tokens'])
            row={k:s[k] for k in ('arm','seed','step','loss_tokens','processed_tokens','parameters','changed_tensors','first_loss','last_loss','delta_norm','init_sha256','final_sha256','adapter_file_sha256','train_seconds')}
            row.update(reload_error=r['enabled_max_abs_difference'],probe_change=r['enabled_max_abs_change'],probe_n=r['checked_logits'],disabled_w0=r['disabled_equals_w0'])
            train.append(row)
    write(target/'weights.jsonl',train)
    for seed in (17,29,43):
        assert len({x['init_sha256'] for x in train if x['seed']==seed})==1
    for f in ('W0','teacher_dev'):
        rows=lines('control/dev/'+f+'.jsonl')
        z=[x for row in rows for x in row['calls']] if f=='W0' else rows
        emit('breakdown','dev/'+f,'model',len(z),sum(x['seconds'] for x in z),sum(x['cpu'] for x in z),'NA',sum(x['nin'] for x in z),len(z))
    for student in ('W0','W2'):
        d=P('teacher')/student
        calls=[e for e in lines(d/'events.jsonl') if e['kind']=='call']
        for name in ('student','teacher'):
            z=[x['cost'] for x in calls if x['model']==name]
            emit('breakdown',student+'/'+name,'actual probe inference',len(z),sum(x['seconds'] for x in z),sum(x['cpu'] for x in z),'NA',sum(x['nin'] for x in z),sum(x['nout'] for x in z))
        f=read(d/'frozen.json')
        emit('breakdown',student+'/engine','including restore & child cpu',len(calls),f['seconds'],f['cpu']+f['child_cpu'])
    for group,dd in read('reports/metrics.json').items():
        if group not in ['blind','diag']:continue
        for k,r in dd['rows'].items():
            emit('breakdown',group+'/'+k,'model only, amortized',r['calls'],r['batch_share_s'],r['model_cpu'],'NA',r['input_tokens'],r['new_tokens'])
            emit('deployment',group+'/'+k,'EDA charged on measured transition',r['checks'],r['tool_seconds'])
    atomic(target/'COSTS.csv',out.getvalue())
if __name__=='__main__':
    import sys
    costs(sys.argv[1] if len(sys.argv)>1 else 'reports')
