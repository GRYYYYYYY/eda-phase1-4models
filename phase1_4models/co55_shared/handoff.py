"""Fresh, scoped continuation following a local NOT_SENT, with two bound B work areas."""
import base64, hashlib
from .advance import os, read, pin, pkg, Path, sources, shutil, subprocess, unpack, json

def build(r,f):
    assert __debug__ and not os.getenv('SSY_AUTH_FILE')
    subprocess.run(['sha256sum','--quiet','-c','FINAL_SHA256SUMS'],cwd=r,check=True)
    rev=read(r/'B/review.json')
    budget=read(r/'B/budget.json')
    old=read(r/'scope.json')
    assert rev['sealed'] and rev['gate_closed']=='pair_budget' and rev['declined']['forwarded'] is False
    assert read(r/'independent.json')['verified'] and rev['gateway_posts']==14 and rev['tool_events']==24
    assert budget['pending_requests']==budget['inflight_micro']==budget['slot_inflight_micro']==0 and budget['final_meter_observed']
    pair=budget['pair_guard_micro']
    assert pair==max(budget['pair_delta_micro'],9890007+budget['guard_micro'])
    slot=budget['slot_guard_micro']
    padded=pair-9890007
    index=read(r/'extracted/index.json')
    point=(r/'extracted/work.point').read_bytes()
    assert point==(r/'from-disk/work.point').read_bytes()
    progress,files=unpack(point,index['identity'],index['point'])
    assert progress['completed_tools']==24 and index['boundary']['completed_requests']==14 and len(files)==21
    tmp=read(r/'overlay/source.json')['temporary']
    digests=dict(old['temporary_digests'])
    assert len(tmp)==45 and all(hashlib.sha256(base64.b64decode(b,validate=True)).hexdigest()==digests[k] for k,b in tmp.items())
    for folder in ('observed-v2','observed-latest'):
        for k,v in read(r/folder/'observed.json')['files'].items():
            src=r/folder/k
            assert pin(src)==v and k not in tmp and k.startswith('tmp/') and '..' not in k
            digests[k]=v
            tmp[k]=base64.b64encode(src.read_bytes()).decode()
    assert len(digests)==54 and 'tmp/testout/4_route.odb' in tmp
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
        "That temporary detailed route exited 0 with 0 violations. These are different versions. Your last session checked /app/src/gcd.v against tb_gcd and tb_full, and /tmp/cand/ref.v against tb_full. All three simulations passed. You also performed power network experiments, restored under /tmp with your t_sp*.tcl scripts and sp*.log, min.py and min.odb. Your last session independently opened each database. Your tr1 and tr2 tests reported slack -3.268 for /tmp/testout/4_route.odb and -3.704 for /app/out/3_grt.odb. "
        "You last created a third variant /tmp/v2.v, ran synthesis and produced /tmp/cand/net_v2.v and /tmp/s_v2.log. This variant has not been routed. No final submission or background job was restored. "
        f"Budget at restart is CNY {(300000000-pair)/1e6:.2f}. Your previous client spent CNY 4.35 to 5.50 for the first five calls and CNY 19 to 21 for fourteen calls. Only a few calls may fit. Save deliverables as you proceed.")
    scope=dict(old,experiment=f.name,previous_slot_micro=slot,previous_padded_micro=padded,previous_pair_micro=pair,
        previous_agent_seconds=elapsed,remaining_seconds=int(57600-elapsed),previous_posts=218,previous_tools=281,workpoint=index['point'],notice=notice,
        parent_manifest=pin(r/'FINAL_SHA256SUMS'),source_manifest=pin(r/'extracted/index.json'),temporary_digests=digests)
    (f/'scope.json').write_text(json.dumps(scope,indent=2))
    def edit(name,a,b):
        p=f/name
        content=p.read_text()
        assert a in content,(name,a)
        p.write_text(content.replace(a,b))
    for name in ('pair_broker.py','overlay/live.py','checks.py'):
        edit(name,repr(old['notice']),repr(notice))
    edit('overlay/live.py',str(old['remaining_seconds']),str(scope['remaining_seconds']))
    edit('overlay/work_seed.py',"['completed_tools']!=65","['completed_tools']!=24")
    edit('overlay/work_seed.py',"['completed_requests']!=41","['completed_requests']!=14")
    edit('overlay/work_seed.py',"len(bundle)!=45","len(bundle)!=54")
    for name in ('checks.py','review.py','test_offline.py','independent.py','authorize.py'):
        for x,y in [('242226328',str(slot)),('246891840',str(padded)),('256781847',str(pair)),('gcd-B-delivery',f.name),('gcd-B-finish','gcd-B-delivery'),('boundary-65','boundary-24')]:
            if x in (f/name).read_text():edit(name,x,y)
    edit('checks.py',"['gateway_posts']==41","['gateway_posts']==14")
    edit('checks.py',"['previous_posts']==204","['previous_posts']==218")
    edit('checks.py',"and prior['guard_micro']=="+str(padded),"and prior['pair_guard_micro']=="+str(pair)+" and prior['guard_micro']<="+str(padded))
    edit('independent.py',"ancestor['guard_micro']=="+str(padded),"ancestor['pair_guard_micro']=="+str(pair)+" and ancestor['guard_micro']<="+str(padded))
    edit('independent.py',"book=ancestor['guard_micro']","book=ancestor['pair_guard_micro']-carry")
    edit('independent.py',"    route={", """    finish={read(f)['body_sha256'] for f in (h.parent/'gcd-B-finish/attempts').glob('*-B-*/post-*.json')}
    assert len(finish)==41 and finish.isdisjoint(bodies)
    route={""")
    edit('test_offline.py','original["metadata"]={"fixture":"x"*235000}','# The earlier large fixture exceeds the remaining pair ceiling.\n        original["metadata"]={"fixture":"x"*235000}\n        check=Account(9890007)\n        check.used=274502248\n        check.slot_used=269836736\n        check.snapshot(269836736,284392255)\n        large=json.dumps(original,separators=(",",":")).encode()\n        self.assertEqual(check.offer(len(large),32768)[0],"pair_budget")\n        self.assertEqual(check.inflight,0)\n        original["metadata"]={"fixture":"x"*150000}')
    for p in f.rglob('*.py'):compile(p.read_bytes(),str(p),'exec')
    print('Verified 21+54 files, 218 prior requests, seconds left',scope['remaining_seconds'])

if __name__=='__main__':
    os.umask(0o077)
    build(Path(os.environ['J']),Path(os.environ['U']))
