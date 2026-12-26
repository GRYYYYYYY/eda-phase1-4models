"""Prepare the new B-only stage after a locally rejected, unsent payload."""
import hashlib, json, shutil, os, subprocess
from pathlib import Path
from co55_recovery.checkpoint import unpack
from co55_settled.stage import sources
pkg=Path(__file__).resolve().parent
read=lambda p:json.loads(p.read_bytes())
pin=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()

def stage(h,r):
    assert __debug__ and not os.getenv('SSY_AUTH_FILE')
    subprocess.run(['sha256sum','--quiet','-c','FINAL_SHA256SUMS'],cwd=h,check=True)
    review=read(h/'B/review.json')
    budget=read(h/'B/budget.json')
    old=read(h/'scope.json')
    assert review['sealed'] and review['gate_closed']=='input_cap'
    assert review['declined']['forwarded'] is False and review['declined']['bytes']==604121
    assert read(h/'independent.json')['verified'] and review['gateway_posts']==24
    assert budget['pending_requests']==budget['inflight_micro']==budget['slot_inflight_micro']==0 and budget['final_meter_observed']
    assert budget['slot_guard_micro']==69076818 and budget['guard_micro']==73742330
    assert budget['pair_guard_micro']==83632337
    index=read(h/'extracted/index.json')
    point=(h/'extracted/work.point').read_bytes()
    assert point==(h/'from-disk/work.point').read_bytes()
    progress,files=unpack(point,index['identity'],index['point'])
    assert progress['completed_tools']==24 and index['boundary']['completed_requests']==24
    assert len(files)==15 and 'tb/tb_full.v' in files
    elapsed=round(old['previous_agent_seconds']+review['agent_seconds'],3)
    assert elapsed==8700.904
    r.mkdir(mode=0o700)
    (r/'attempts').mkdir(mode=0o700)
    for name in [s+'.py' for s in sources]+['segment_audit.py','stage_logs.py','delta_health.py','tool_health.py','watch_settled.py','test_shared.py','guest-original.sh','calibration.json','docker-delta.json','rates.json']:
        shutil.copyfile(h/name,r/name)
    shutil.copytree(h/'overlay',r/'overlay')
    (r/'overlay/source.point').write_bytes(point)
    (r/'overlay/source.json').write_text(json.dumps(dict(index,progress=progress,point_sha256=index['point'])))
    for name,target in [('extended.py','budget_v2.py'),('review_extended.py','review_budget.py'),('meter_prefix.py','meter_prefix.py')]:
        shutil.copyfile(pkg/name,r/target)
    notice=("\n\nWorkspace status: Continue this interrupted B attempt from your own restored files under /app. "
        "Your last steps were to update src/gcd.v, run tb/tb_gcd.v and tb/tb_full.v with Icarus, and rerun Yosys. "
        "Your latest synthesis outputs are out/gcd_synth.v, out/gcd_synth.json and out/synth.log. "
        "Your constraint.sdc, flow scripts and model/cyc*.py are also restored. "
        "The existing out/flow1.log predates the revised RTL. No background processes or final physical artifacts were restored. "
        "The previous client reached the transport size limit. Continue from the current workspace. Save work as you proceed.")
    scope=dict(old,experiment=r.name,previous_slot_micro=69076818,previous_pair_micro=83632337,
               previous_padded_micro=73742330,previous_agent_seconds=elapsed,remaining_seconds=int(57600-elapsed),
               previous_posts=78,previous_tools=88,workpoint=index['point'],notice=notice,
               parent_manifest=pin(h/'FINAL_SHA256SUMS'),source_manifest=pin(h/'extracted/index.json'),
               input_bytes_limit=3000000,context_tokens=1000000)
    (r/'scope.json').write_text(json.dumps(scope,indent=2))
    shutil.copyfile(h/'consent.json',r/'consent.json')
    def edit(name,a,b):
        p=r/name
        s=p.read_text()
        assert a in s,(name,a)
        p.write_text(s.replace(a,b))
    for name in ('pair_broker.py','overlay/live.py','checks.py'):
        edit(name,repr(old['notice']),repr(notice))
    edit('overlay/live.py','51671',str(scope['remaining_seconds']))
    edit('guest.py','size <= 800000','size <= 3000000')
    edit('overlay/work_seed.py',"['completed_tools']!=25","['completed_tools']!=24")
    edit('overlay/work_seed.py',"['completed_requests']!=16","['completed_requests']!=24")
    edit('overlay/work_seed.py','len(files)!=11','len(files)!=15')
    edit('dry_review.py',"['restored'])==11","['restored'])==15")
    for f in ['checks.py','review.py','test_offline.py','independent.py']:
        for x,y in [('42314087','69076818'),('46979599','73742330'),('56869606','83632337')]:
            if x in (r/f).read_text():edit(f,x,y)
    edit('checks.py',"'gcd-B-shared'",repr(r.name))
    edit('checks.py',"'gcd-B-prefix'","'gcd-B-shared'")
    edit('checks.py',"'work_control.py','independent.py'", "'work_control.py','meter_prefix.py','independent.py'")
    edit('checks.py',"['gateway_posts']==16","['gateway_posts']==24")
    edit('checks.py',"B/boundary-25.json","B/boundary-24.json")
    edit('checks.py',"['previous_posts']==54","['previous_posts']==78")
    edit('checks.py',">=600000+4096+MAX_OUT","==1000000")
    edit('test_offline.py',"here.parent/'gcd-B-settled/dry1/","here/'dry1/")
    edit('test_offline.py',"here.parent/f'gcd-B-settled/dry1/","here/f'dry1/")
    edit('test_shared.py','243996,466796,BYTES','243996,466796,604121')
    edit('test_shared.py','max_tokens=MAX_OUT,messages=[\'abc\']',"max_tokens=MAX_OUT,messages=[dict(role='user',content='abc')]")
    edit('test_shared.py','{"max_tokens":100}', '{"max_tokens":100,"messages":[]}')
    edit('independent.py','gcd-B-prefix/','gcd-B-shared/')
    edit('independent.py',"    prior_bodies=", """    more={read(f)['body_sha256'] for f in (h.parent/'gcd-B-prefix/attempts').glob('*-B-*/post-*.json')}
    assert len(more)==16 and more.isdisjoint(bodies)
    prior_bodies=""")
    edit('independent.py',"""        if row['input_bytes']>600000:return 'input_cap'
        maximum=(4096+row['input_bytes'])*56+row['max_output']*140
        assert maximum==row['charge_ceiling_micro']
        if maximum>42000000:return 'request_cap'""","""        if row['input_bytes']>3000000:return 'input_cap'
        length=min(4096+row['input_bytes'],1000000)
        maximum=length*56+row['max_output']*140
        assert maximum==row['charge_ceiling_micro']
        if row['anchor_seq'] is not None:
            assert previous and row['anchor_seq']==previous['seq'] and row['prefix_sha256']==previous['context_sha256']
            last=previous['usage']
            assert row['anchor_input']==sum(v for k,v in last.items() if 'input' in k)
            assert row['history_output']==prior_output-last['output_tokens'] and row['suffix_bytes']>=256
            length=min(length,4096+row['anchor_input']+row['history_output']+row['suffix_bytes'])
        assert row['input_limit']==length
        assert row['single_ceiling_micro']==length*56+row['max_output']*140
        if row['single_ceiling_micro']>42000000:return 'request_cap'""")
    edit('independent.py','    previous=None','    previous=None\n    prior_output=0')
    edit('independent.py','        previous=row','        previous=row\n        prior_output+=d')
    edit('independent.py',"0<a+b+c<=row['input_bytes']+4096", "0<a+b+c<=row['input_limit']")
    for p in r.rglob('*.py'):compile(p.read_bytes(),str(p),'exec')
    print('Verified unsent gate, retained 15 files, paid requests 78, seconds left',scope['remaining_seconds'])

if __name__=='__main__':
    os.umask(0o077)
    stage(Path(os.environ['H']),Path(os.environ['R']))
