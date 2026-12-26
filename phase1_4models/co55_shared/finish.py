"""Fresh, scoped continuation following a local NOT_SENT, with two bound B work areas."""
import base64
from .advance import os, read, pin, pkg, Path, sources, shutil, subprocess, unpack, json

def build(r,f):
    assert __debug__ and not os.getenv('SSY_AUTH_FILE')
    subprocess.run(['sha256sum','--quiet','-c','FINAL_SHA256SUMS'],cwd=r,check=True)
    rev=read(r/'B/review.json')
    budget=read(r/'B/budget.json')
    old=read(r/'scope.json')
    assert rev['sealed'] and rev['gate_closed']=='request_cap' and rev['declined']['forwarded'] is False
    assert read(r/'independent.json')['verified'] and rev['gateway_posts']==85 and rev['tool_events']==104
    assert budget['pending_requests']==budget['inflight_micro']==budget['slot_inflight_micro']==0 and budget['final_meter_observed']
    assert budget['pair_guard_micro']==224209169 and budget['guard_micro']==214319162
    slot=budget['slot_guard_micro']
    assert slot==209653650
    index=read(r/'extracted/index.json')
    point=(r/'extracted/work.point').read_bytes()
    assert point==(r/'from-disk/work.point').read_bytes()
    progress,files=unpack(point,index['identity'],index['point'])
    assert progress['completed_tools']==104 and index['boundary']['completed_requests']==85 and len(files)==21
    tmp={}
    digests={}
    for folder in ('observed-temp','observed-constr'):
        for k,v in read(r/folder/'observed.json')['files'].items():
            src=r/folder/k
            assert pin(src)==v and k not in tmp and k.startswith('tmp/') and '..' not in k
            digests[k]=v
            tmp[k]=base64.b64encode(src.read_bytes()).decode()
    assert len(digests)==13 and 'tmp/testout/4_route.odb' in tmp
    elapsed=round(old['previous_agent_seconds']+rev['agent_seconds'],3)
    assert elapsed<57600
    f.mkdir(mode=0o700)
    (f/'attempts').mkdir(mode=0o700)
    for name in [s+'.py' for s in sources]+['meter_prefix.py','budget_v2.py','review_budget.py','segment_audit.py','stage_logs.py','check_route_logs.py','delta_health.py','tool_health.py','watch_settled.py','test_shared.py','guest-original.sh','calibration.json','docker-delta.json','rates.json','consent.json','authorize.py']:
        shutil.copyfile(r/name,f/name)
    shutil.copytree(r/'overlay',f/'overlay')
    (f/'overlay/source.point').write_bytes(point)
    (f/'overlay/source.json').write_text(json.dumps(dict(index,progress=progress,point_sha256=index['point'],temporary=tmp,temporary_digests=digests)))
    notice=("\n\nWorkspace status: Continue this interrupted B attempt from your own restored files. "
        "Your /app files include your modified RTL, constraints, scripts, netlists, out/2_place.odb, out/3_grt.odb, and out/stage_route.log from the timed out run. "
        "Your separate temporary run is restored at its original paths: /tmp/cand/ref.v, net_ref1.v, synth_eval.tcl, s_ref1.log and c_005d.constr in /tmp/cand, /tmp/flow_test.tcl, and /tmp/testout including 4_route.odb, route.log and route_drc.rpt. "
        "That temporary detailed route exited 0. The two work areas are different versions. No final submission or background job was restored. The last client hit a local request size/cost check. Continue from your own existing work. Save work as you proceed.")
    scope=dict(old,experiment=f.name,previous_slot_micro=slot,previous_padded_micro=214319162,previous_pair_micro=224209169,
        previous_agent_seconds=elapsed,remaining_seconds=int(57600-elapsed),previous_posts=163,previous_tools=192,workpoint=index['point'],notice=notice,
        parent_manifest=pin(r/'FINAL_SHA256SUMS'),source_manifest=pin(r/'extracted/index.json'),temporary_digests=digests)
    (f/'scope.json').write_text(json.dumps(scope,indent=2))
    def edit(name,a,b):
        p=f/name
        content=p.read_text()
        assert a in content,(name,a)
        p.write_text(content.replace(a,b))
    for name in ('pair_broker.py','overlay/live.py','checks.py'):
        edit(name,repr(old['notice']),repr(notice))
    edit('overlay/live.py','48899',str(scope['remaining_seconds']))
    edit('overlay/work_seed.py',"['completed_tools']!=24","['completed_tools']!=104")
    edit('overlay/work_seed.py',"['completed_requests']!=24","['completed_requests']!=85")
    edit('overlay/work_seed.py','len(files)!=15','len(files)!=21')
    edit('overlay/work_seed.py','    atomic(out/',(pkg/'restore_tmp.py.fixture').read_text()+'    atomic(out/')
    edit('overlay/work_seed.py',"restored=src['members']", "temporary=temp,restored=src['members']")
    edit('dry_review.py',"['restored'])==15","['restored'])==21\nassert core.load(p/'restored.json')['temporary']==core.load(here/'scope.json')['temporary_digests']")
    for name in ('checks.py','review.py','test_offline.py','independent.py','authorize.py'):
        for x,y in [('69076818',str(slot)),('73742330','214319162'),('83632337','224209169'),('gcd-B-route',f.name),('gcd-B-shared','gcd-B-route'),('boundary-24','boundary-104')]:
            if x in (f/name).read_text():edit(name,x,y)
    edit('authorize.py',"=='input_cap'","=='request_cap'")
    edit('checks.py',"['gateway_posts']==24","['gateway_posts']==85")
    edit('checks.py',"['previous_posts']==78","['previous_posts']==163")
    edit('independent.py',"    more={", """    assert read(p/'restored.json')['temporary']==source['temporary_digests']==read(h/'scope.json')['temporary_digests']
    interim={read(f)['body_sha256'] for f in (h.parent/'gcd-B-shared/attempts').glob('*-B-*/post-*.json')}
    assert len(interim)==24 and interim.isdisjoint(bodies)
    more={""")
    for p in f.rglob('*.py'):compile(p.read_bytes(),str(p),'exec')
    print('Verified B route, 21+13 files, previous posts 163, seconds left',scope['remaining_seconds'])

if __name__=='__main__':
    os.umask(0o077)
    build(Path(os.environ['R']),Path(os.environ['F']))
