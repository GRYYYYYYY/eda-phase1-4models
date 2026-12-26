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
    assert read(r/'independent.json')['verified'] and rev['gateway_posts']==41 and rev['tool_events']==65
    assert budget['pending_requests']==budget['inflight_micro']==budget['slot_inflight_micro']==0 and budget['final_meter_observed']
    assert budget['pair_guard_micro']==256781847 and budget['guard_micro']==246891840
    slot=budget['slot_guard_micro']
    assert slot==242226328
    index=read(r/'extracted/index.json')
    point=(r/'extracted/work.point').read_bytes()
    assert point==(r/'from-disk/work.point').read_bytes()
    progress,files=unpack(point,index['identity'],index['point'])
    assert progress['completed_tools']==65 and index['boundary']['completed_requests']==41 and len(files)==21
    tmp=read(r/'overlay/source.json')['temporary']
    digests=dict(old['temporary_digests'])
    assert len(tmp)==13 and all(hashlib.sha256(base64.b64decode(b,validate=True)).hexdigest()==digests[k] for k,b in tmp.items())
    for folder in ('observed-checks','observed-pdn','observed-extra'):
        for k,v in read(r/folder/'observed.json')['files'].items():
            src=r/folder/k
            assert pin(src)==v and k not in tmp and k.startswith('tmp/') and '..' not in k
            digests[k]=v
            tmp[k]=base64.b64encode(src.read_bytes()).decode()
    assert len(digests)==45 and 'tmp/testout/4_route.odb' in tmp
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
        "That temporary detailed route exited 0 with 0 violations. These are different versions. Your last session checked /app/src/gcd.v against tb_gcd and tb_full, and /tmp/cand/ref.v against tb_full. All three simulations passed. You also performed power network experiments, restored under /tmp with your t_sp*.tcl scripts and sp*.log, min.py and min.odb. You last checked GDS tooling. No final submission or background job was restored. This is a limited continuation with about CNY 43 of API budget remaining at restart. Save your deliverables as you proceed.")
    scope=dict(old,experiment=f.name,previous_slot_micro=slot,previous_padded_micro=246891840,previous_pair_micro=256781847,
        previous_agent_seconds=elapsed,remaining_seconds=int(57600-elapsed),previous_posts=204,previous_tools=257,workpoint=index['point'],notice=notice,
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
    edit('overlay/work_seed.py',"['completed_tools']!=104","['completed_tools']!=65")
    edit('overlay/work_seed.py',"['completed_requests']!=85","['completed_requests']!=41")
    edit('overlay/work_seed.py',"len(bundle)!=13","len(bundle)!=45")
    edit('overlay/work_seed.py',"tcl|constr|v|log|rpt|odb","tcl|constr|v|log|rpt|odb|py|sp|vsrc|volt")
    for name in ('checks.py','review.py','test_offline.py','independent.py','authorize.py'):
        for x,y in [('209653650',str(slot)),('214319162','246891840'),('224209169','256781847'),('gcd-B-finish',f.name),('gcd-B-route','gcd-B-finish'),('boundary-104','boundary-65')]:
            if x in (f/name).read_text():edit(name,x,y)
    edit('authorize.py',"=='request_cap'","=='pair_budget'")
    edit('checks.py',"['gateway_posts']==85","['gateway_posts']==41")
    edit('checks.py',"['previous_posts']==163","['previous_posts']==204")
    edit('independent.py',"    interim={", """    route={read(f)['body_sha256'] for f in (h.parent/'gcd-B-route/attempts').glob('*-B-*/post-*.json')}
    assert len(route)==85 and route.isdisjoint(bodies)
    interim={""")
    shutil.copyfile(pkg/'verified.py',f/'budget_v2.py')
    shutil.copyfile(pkg/'review_verified.py',f/'review_budget.py')
    edit('independent.py',"""        maximum=length*56+row['max_output']*140
        assert maximum==row['charge_ceiling_micro']
""","")
    edit('independent.py',"        assert row['input_limit']==length","""        maximum=length*56+row['max_output']*140
        assert maximum==row['charge_ceiling_micro']
        assert row['input_limit']==length""")
    edit('test_shared.py','60587520','(196096*56+32768*140)')
    with (f/'test_shared.py').open('a') as test:
        test.write("""
    def test_prior_gate_replay(self):
        a=Account()
        a.snapshot(242226328,256781847)
        n=706128
        why,row=a.offer(n,32768,145908+128919+31761)
        self.assertIsNone(why)
        self.assertEqual(row['charge_ceiling_micro'],21985824)
        self.assertEqual(row['single_ceiling_micro'],row['charge_ceiling_micro'])
        self.assertEqual(row['reserve_micro'],0)
        self.assertEqual(a.offer(n,32768)[0],'request_cap')
        a.snapshot(242226328,PAIR-21985824)
        self.assertIsNone(a.offer(n,32768,306588)[0])
        a.snapshot(242226328,PAIR-21985824+1)
        self.assertEqual(a.offer(n,32768,306588)[0],'pair_budget')
""")
    for p in f.rglob('*.py'):compile(p.read_bytes(),str(p),'exec')
    print('Verified 21+45 files, 204 prior requests, seconds left',scope['remaining_seconds'])

if __name__=='__main__':
    os.umask(0o077)
    build(Path(os.environ['F']),Path(os.environ['J']))
