"""Offline staging for the audited handoff runner. Never launches a VM or grants access."""
from pathlib import Path
import shutil
import json
import os
from decimal import Decimal
import fcntl
from .lineage import inventory, sources, sha, PARENT as old, STORE as evidence, HISTORY, read, MODEL, SLOT
from .host import validate_scope
from .journal import POLICY

base=Path(__file__).resolve().parent
here=evidence/'gcd-B-metered'
def replace(body, a, b):
    if a not in body: raise ValueError('baseline mismatch: '+a[:50])
    return body.replace(a,b)
def section(body, a, b, new):
    lo=body.index(a)
    hi=body.index(b,lo+len(a))
    return body[:lo]+new+body[hi:]
def put(name,data):
    dest=here/name
    if isinstance(data,dict):
        data=json.dumps(data,ensure_ascii=False,sort_keys=True,indent=2)+'\n'
    if isinstance(data,str):data=data.encode()
    if dest.is_symlink():raise ValueError('symlink')
    if dest.exists() and dest.read_bytes()==data:return
    if (here/'dry1').exists() and name in ('guest.py','gate_control.py','start_vm.py','wire.py','pair_broker.py','fixture_v2.py','scope.json') or (here/'dry1').exists() and name.startswith('overlay/'):
        raise RuntimeError('cannot change a tested guest or relay')
    dest.write_bytes(data)
def body(name):
    return (old/name).read_text()

def stage():
    assert __debug__ and not os.getenv('SSY_AUTH_FILE') and not (here/'B').exists()
    assert not (here/'checked.json').exists() and not (here/'owner-explore.json').exists()
    assert not list((here/'attempts').iterdir())
    (here/'overlay').mkdir(exist_ok=True,mode=0o700)
    for name in ('guest-original.sh','wire.py','calibration.json','docker-delta.json','rates.json',
                 'meter_prefix.py','segment_audit.py','stage_logs.py','check_route_logs.py','delta_health.py',
                 'tool_health.py','watch_settled.py','checkstage.py','progress.py','monitor.py','diag.py',
                 'overlay/gcd_guard.py','overlay/platform_check.py','overlay/tool_watch.py','overlay/work_checkpoint.py'):
        put(name,(old/name).read_bytes())
    for src,dst in [('account.py','budget_v2.py'),('review.py','review_budget.py'),('journal.py','journal.py'),
                    ('host.py','host.py'),('lineage.py','lineage.py'),('control_extra.py','control_extra.py')]:
        put(dst,(base/src).read_bytes())
    history=inventory()
    src=sources()
    diag=read(evidence/'odb-check/exact/raw/verified.json')
    assert (diag['tcl'] and diag['embedded'] and diag['originals_unchanged'] and diag['posts']==0 and
            diag['db']==src['temporary_digests']['tmp/testout/4_route.odb'] and
            diag['checkpoint']==src['point'] and diag['image']==src['identity']['image'])
    put('ancestors.json',history)
    put('overlay/source.json',src)
    put('overlay/source.point',(old/'extracted/work.point').read_bytes())
    directive=evidence/'owner-direction.txt'
    assert directive.is_file() and not directive.stat().st_mode&0o077
    put('consent.json',dict(authority='project_owner_direct',independent_review=False,
        source='Current project owner message, explicit Phase 1.3 override',message=directive.read_text(),
        instruction_sha256=sha(directive),policy=POLICY,model=MODEL,slot=SLOT,official=False,
        training_use='evaluation_only',provider='ssy',previous_consent_sha256=sha(old/'consent.json')))
    baseline=read(old/'scope.json')
    previous=read(old/'B/budget.json')
    time_left=float(Decimal(57600)-Decimal(str(history['seconds'])))
    notice=baseline['notice'].split(' Budget at restart')[0].replace('Your last session','Your earlier session')
    notice+=(' The latest interrupted work inspected those files and then failed on ordinary Python import odb. '
        'Environment verified read-only on your own temporary route: regular python3 does not provide odb. '
        'Use OpenROAD embedded Python (openroad -no_init -exit -python script.py) or OpenROAD Tcl read_db instead. '
        'Continue from the restored work without replaying completed commands. Reuse matching results and only recompute '
        'downstream work affected by changes. Finish timing verification, final ODB, GDS and submission for one consistent '
        'version according to the original instructions. All original acceptance and official checkpoint rules apply. '
        f'No prior official checkpoints were used. Remaining solving time at restart is {time_left:.3f} seconds.')
    keys=('slots','route','concurrency','paid_retries','training_use','original_manifest','candidate','task_seconds',
          'checkpoints','requires_separate_spend_authorization','official','previous_guard_manifest',
          'max_output','input_bytes_limit','context_tokens')
    scope={k:baseline[k] for k in keys}
    scope.update(experiment=here.name,model=MODEL,provider='ssy',policy=POLICY,single_cny=None,
        slot_cny=None,pair_cny=None,reserve_micro=0,previous_posts=history['posts'],
        previous_tools=history['tools'],previous_agent_seconds=history['seconds'],remaining_seconds=time_left,
        workpoint=src['point'],previous_slot_micro=previous['slot_usage_micro'],
        previous_pair_micro=previous['pair_guard_micro'],previous_usage_micro=previous['usage_guard_micro'],
        previous_meter_delta_micro=previous['delta_micro'],previous_pair_delta_micro=previous['pair_delta_micro'],
        previous_carry_micro=previous['pair_guard_micro']-previous['usage_guard_micro'],
        parent_manifest=sha(old/'FINAL_SHA256SUMS'),source_manifest=sha(here/'overlay/source.json'),
        parent=old.name,consent_sha256=sha(here/'consent.json'),notice=notice,temporary_digests=src['temporary_digests'])
    validate_scope(scope)
    put('scope.json',scope)
    def substitute(text):
        for typ in (str,lambda s:s.encode()):
            a,b=repr(typ(baseline['notice'])),repr(typ(notice))
            text=text.replace(a,b)
        assert "Only a few calls" not in text
        return text
    seed=body('overlay/work_seed.py')
    seed=replace(seed,"progress['completed_tools']!=24","progress['completed_tools']!=src['boundary']['tool']")
    seed=replace(seed,"src['boundary']['completed_requests']!=14",f"src['boundary']['completed_requests']!={src['boundary']['completed_requests']}")
    seed=replace(seed,'len(files)!=21','len(files)!=len(src["members"])')
    seed=replace(seed,'len(bundle)!=54','len(bundle)!=len(src["temporary_digests"])')
    seed=replace(seed,"if (progress!=src['progress']",f"if (src['point_sha256']!={src['point']!r} or progress!=src['progress']")
    put('overlay/work_seed.py',seed)
    live=substitute(body('overlay/live.py'))
    live=replace(live,'30336',repr(time_left))
    live=section(live,'            result = await environment.exec(\n                command=command,','            return dict(\n                exit=result.return_code,',"""            try:
                result = await environment.exec(
                    command=command, cwd='/app', user='ic_atlas', timeout_sec=remaining
                )
            except Exception as error:
                from types import SimpleNamespace
                result = SimpleNamespace(return_code=124 if isinstance(error,TimeoutError) else 125,
                    stdout='',stderr='Execution exception: '+type(error).__name__)
            if record:
                append_tool(dict(event='result', exit=result.return_code, stdout=result.stdout or '',
                                 stderr=result.stderr or ''))
                from work_boundary import checkpoint
                tool_count += 1
                await checkpoint(environment,self.out,start,tool_count,command,result.return_code,
                                 result.stdout or '',result.stderr or '',"""+repr(time_left)+""")
""")
    put('overlay/live.py',live)
    boundary=section(body('overlay/work_boundary.py'),'async def checkpoint(', 'def runner(', (base/'guest_support.py').read_text()+'\n')
    put('overlay/work_boundary.py',boundary)
    control=body('work_control.py').replace('account,fixture=False','account,fixture,barrier')
    control=replace(control,"    path=folder/f'boundary-", """    from control_extra import record
    if sha is None:
        return record(folder,req,attempt,prior,account,fixture,barrier,write)
    path=folder/f'boundary-""")
    control=replace(control,'latest_body=prior[-1]',"outcome=req['outcome'],latest_body=prior[-1]")
    control=replace(control,'    if sha is None: return False',"""    if state['outcome']!=req['outcome']:raise ValueError('changed outcome')
    record(folder,req,attempt,prior,account,fixture,barrier,write)""")
    put('work_control.py',control)
    put('gate_control.py',body('gate_control.py').replace('settled_usage_only',POLICY).replace(
        '("slot_budget", "pair_budget", "input_cap", "request_cap")','("input_cap",)').replace(
        'budget_stopped','transport_stopped').replace('P1_BUDGET_STOP','P1_TRANSPORT_STOP'))
    guest=replace(body('guest.py'),"in ('test','A','B')","in ('test','B')")
    guest=replace(guest,"    for f in (\"start\",\"limits\")", """    policy=h['limits']
    assert policy['meter']==policy['policy_name']=='meter_only_v1'
    assert all(policy[k] is None for k in ('single_cny','slot_cny','pair_cny','pilot','total'))
    assert policy['reserve_micro']==0 and policy['paid_retries'] is False and policy['concurrency']==1
    assert policy['allow_retry'] is False and h['start']['official'] is False
    print('METER_ONLY_GUEST_VERIFIED',flush=True)
    for f in ("start","limits")""")
    put('guest.py',guest)
    start=replace(body('start_vm.py'),'str(out.parent/"gcd-redo/cal/raw")','str(out.parents[1]/"p12/gcd-redo/cal/raw")')
    start=replace(start,'except Exception as e:\n            print("broker stopped"',"""except Exception as e:
            if mode=='B':
                from lineage import JOURNAL, Journal
                log=Journal(JOURNAL)
                log.incident('REQUEST_UNCERTAIN' if log.pending() else 'PROVIDER_ERROR','broker-terminated')
                log.close()
            print("broker stopped" """)
    put('start_vm.py',start)
    host(scope,substitute)
    audit(scope)
    tests(scope)

def host(scope,substitute):
    checks=substitute(body('checks.py')).replace("here.parent/","HISTORY/")
    checks=replace(checks,"import core, manage, receipts","""import core, manage, receipts
from lineage import HISTORY, PARENT, STORE, JOURNAL, Journal, Boundary, validate_scope, reconcile_parent, sha
from journal import POLICY, SLOT
from host import MODEL""")
    checks=section(checks,"    grant=core.load(grant_file)","    hold=receipts.PRIVATE",'''    grant=core.load(grant_file)
    scope=core.load(decision)
    validate_scope(scope)
    direct=core.load(here/'consent.json')
    require(grant['experiment']==scope['experiment']==here.name and grant['model']==MODEL==channel.MODEL==scope['model']
            and grant['provider']==scope['provider']=='ssy' and grant['slot']==SLOT==core.SLOTS[1]['run_id']
            and scope['training_use']==grant['training_use']=='evaluation_only'
            and grant['authority']==direct['authority']=='project_owner_direct' and grant['approved'] is True
            and grant['independent_review'] is direct['independent_review'] is False and grant['official'] is False
            and grant['automatic_paid_retries'] is False and grant['paid_retries'] is False and grant['concurrency']==1
            and grant['reserve_micro']==0 and grant['policy']==scope['policy']==direct['policy']==POLICY
            and all(grant[k] is None for k in ('slot_cny','single_cny','pair_cny')), 'approval')
    require(grant['consent_sha256']==scope['consent_sha256']==receipts.pin(here/'consent.json')
            and direct['instruction_sha256']==sha(STORE/'owner-direction.txt')
            and direct['message']==(STORE/'owner-direction.txt').read_text()
            and grant['scope_sha256']==receipts.pin(decision)
            and grant['offline_pin']==receipts.pin(here/'checked.json')
            and all(grant[k]==scope[k] for k in ('workpoint','parent_manifest','previous_posts','previous_tools',
               'previous_agent_seconds','remaining_seconds','source_manifest')), 'grant_binding')
''')
    checks=section(checks,'    files+=[here/f for f in (','    return {str(f.relative_to(core.ROOT)):',"""    files+=list(here.glob('*.py'))+list((here/'overlay').glob('*'))
    files+=[here/f for f in ('guest-original.sh','scope.json','consent.json','rates.json','docker-delta.json','calibration.json','ancestors.json')]
    files+=[HISTORY/'owner'/f for f in ('broker.py','channel.py')]
    files+=[HISTORY/'gcd-redo/cal/RAW_SHA256SUMS',PARENT/'FINAL_SHA256SUMS',STORE/'owner-direction.txt']
    files+=[core.ROOT/'co55_metered'/f for f in ('account.py','review.py','journal.py','host.py','lineage.py','control_extra.py','guest_support.py','deploy.py','reconcile.py')]
""")
    checks=section(checks,"    require(core.load(redo/'B/budget.json')", 'def fetch_meter():',"""    current=reconcile_parent(scope)
    require(read_closed_parent(scope),'parent_not_closed')
    if JOURNAL.exists():
        log=Journal(JOURNAL)
        try:
            guard=Boundary(log,scope)
            require(not guard.reconcile_required() and log.head()=={k:current[k] for k in ('posts','tools','point')},'reconcile_first')
        finally:
            log.close()

def read_closed_parent(scope):
    row=core.load(PARENT/'B/budget.json')
    return (row['final_meter_observed'] and not row['pending_requests'] and not row['inflight_micro']
            and not row['slot_inflight_micro'] and row['slot_usage_micro']==scope['previous_slot_micro']
            and row['usage_guard_micro']==scope['previous_usage_micro']
            and row['pair_guard_micro']==scope['previous_pair_micro']
            and core.load(PARENT/'independent.json')['verified']
            and core.load(PARENT/'B/review.json')['declined']['forwarded'] is False)

""")
    checks=section(checks,'        self.account=Account(', '        self.observe(self.start)',"""        self.scope=core.load(decision)
        self.barrier=Boundary(Journal(JOURNAL),self.scope)
        self.account=Account(self.scope['previous_carry_micro'])
        self.account.used=self.scope['previous_usage_micro']
        self.account.slot_used=self.scope['previous_slot_micro']
        save(results/'carry.json',{k:v for k,v in self.scope.items() if k.startswith('previous_')})
""")
    checks=replace(checks,'self.account.snapshot(269836736+change,284392255+change)',"""self.account.snapshot(self.scope['previous_meter_delta_micro']+change,
                              self.scope['previous_pair_delta_micro']+change)""")
    checks=replace(checks,"        save(self.results/'budget.json',dict(self.account.close(),final_meter_observed=verified))","""        uncertain=self.barrier.reconcile_required()
        save(self.results/'budget.json',dict(self.account.close(),final_meter_observed=verified,
            unresolved_send=uncertain,platform_invoice='PENDING_REVIEW'))
        if not verified:self.barrier.log.incident('METER_WARNING','final-get')
        if not uncertain:self.barrier.log.incident('FINISHED','solver-ended')
        self.barrier.log.close()""")
    put('checks.py',checks)
    broker=substitute(body('pair_broker.py')).replace("here.parent/'owner'","HISTORY/'owner'")
    broker=replace(broker,'from wire import Wire',"""from wire import Wire
from lineage import HISTORY, STORE, initialize_at_launch, JOURNAL
from journal import Journal
from host import Boundary
""")
    broker=replace(broker,'    snapshot()\ndef config',"""    snapshot()
    initialize_at_launch(core.load(decision))
def config""")
    broker=replace(broker,"limits=dict(meter='settled_usage_only',unit='CNY',pilot=300,total=300,independent_slot_cap=False,", """limits=dict(meter='meter_only_v1',policy_name='meter_only_v1',unit='CNY',pilot=None,total=None,
        single_cny=None,slot_cny=None,pair_cny=None,independent_slot_cap=False,paid_retries=False,reserve_micro=0,
        concurrency=1,training_use='evaluation_only',channel='ssy',""")
    broker=replace(broker,"        meter=Meter(results,mode)","""        meter=Meter(results,mode)
        barrier=meter.barrier
    else:
        scope=core.load(decision)
        barrier=Boundary(Journal.create(results/'mock.sqlite3',prior_posts=scope['previous_posts'],
            prior_tools=scope['previous_tools'],prior_point=scope['workpoint']),scope)""")
    broker=replace(broker,"fixture=Fixture(results)","fixture=Fixture(results,barrier)")
    broker=replace(broker,"account,mode=='test')","account,mode=='test',barrier)")
    broker=replace(broker,"                if \"output_stop\" in reply:\n                    stopped=True", """                if "output_stop" in reply:
                    barrier.log.incident('PROVIDER_ERROR','native-output-limit:'+str(count))
                    stopped=True""")
    broker=replace(broker,"            save(results/'stopped.json',dict(sequence=count,code=reason,ts=time.time()))","""            if not barrier.reconcile_required():
                barrier.log.incident('INPUT_TOO_LARGE' if reason=='input_cap' else 'PROVIDER_ERROR','gateway:'+str(count))
            save(results/'stopped.json',dict(sequence=count,code=reason,ts=time.time(),
                                             forwarded=(ledger/f'post-{count}.json').exists()))""")
    broker=replace(broker,"        fixture.prepare(req,data,prior,slot)","""        fixture.prepare(req,data,prior,slot)""")
    broker=replace(broker,"cat tb/restart.txt'","cat tb/restart.txt && /usr/bin/python3 -I -c \"import odb\"'")
    put('pair_broker.py',broker)
    forward=replace(body('forward.py'),'from live import safe',"""from live import safe
from lineage import sync""")
    forward=replace(forward,'co.sock.settimeout(240)','co.sock.settimeout(540)')
    forward=replace(forward,"        row.update(tls=co.sock.version(),sent_at=time.time())","""        row.update(tls=co.sock.version())
        require(row['tls'].startswith('TLS') and not (ledger/f'post-{n}.json').exists()
                and not (ledger/f'response-{n}.json').exists(),'existing_entry')
        require(meter.barrier.before_post(row,data)=='SEND_ONCE','no_delivery')
        row.update(sent_at=time.time())""")
    forward=replace(forward,"        prior.append(row)", """        require(len(row['tools'])==len(set(row['tools'])) and
                not any(set(r['tools'])&set(row['tools']) for r in prior),'duplicate_tool')
        receipt=ledger/f'response-{n}.json'
        save(receipt,row)
        sync(ledger)
        require(meter.barrier.after_verified_response(receipt)=='RECORDED','receipt_replay')
        prior.append(row)""")
    forward=replace(forward,"        row['closed_reason']=", """        meter.barrier.reconcile_required()
        row['closed_reason']=""")
    forward=replace(forward,"        save(ledger/f'response-{n}.json',row)", """        if not (ledger/f'response-{n}.json').exists():
            save(ledger/f'response-{n}.json',row)
            sync(ledger)""")
    forward=forward.replace('prior guard','prior metered').replace('used guard','recorded')
    put('forward.py',forward)
    fixture=body('fixture_v2.py').replace('self, folder):','self, folder, barrier):')
    fixture=replace(fixture,'        self.account = Account()',"""        self.barrier=barrier
        self.account=Account()
        self.account.snapshot(49000000,310000000)""")
    fixture=replace(fixture,'        self.row = row',"""        assert self.barrier.before_post(row,data)=='SEND_ONCE'
        save(self.folder/f'mock-post-{row["seq"]}.json',row)
        self.row = row""")
    fixture=replace(fixture,'row.update(status=response.status)','row.update(status=response.status)')
    fixture=replace(fixture,'        row.update(self.account.settle',"""        if not prior: # Deliberately exceed the historical thresholds and input forecast
            row['usage'].update(cache_creation_input_tokens=780000)
        row.update(self.account.settle""")
    fixture=replace(fixture,'        reply = dict(status=200',"""        from lineage import sync
        sync(self.folder)
        assert self.barrier.after_verified_response(self.folder/f'result-{len(prior)}.json')=='RECORDED'
        reply = dict(status=200""")
    fixture=replace(fixture,'        save(self.folder / "fixture-ledger.json"',"""        self.barrier.log.close()
        save(self.folder / "fixture-ledger.json" """)
    put('fixture_v2.py',fixture)
def audit(scope):
    x=replace(body('audit.py'),"    assert target==binding['limits']['target']", """    assert target==binding['limits']['target']
    limits=binding['limits']
    assert limits['policy_name']==limits['meter']=='meter_only_v1'
    assert limits['allow_retry'] is limits['paid_retries'] is False and limits['concurrency']==1
    assert all(limits[k] is None for k in ('pilot','total','single_cny','slot_cny','pair_cny'))
    assert limits['reserve_micro']==0 and binding['start']['official'] is False
    assert 'METER_ONLY_GUEST_VERIFIED' in log
    assert binding['start']['notice_sha256']==core.plan.sha(core.load(decision)['notice'].encode())""")
    put('audit.py',x)
    dry=body('dry_review.py').replace('==21',"==len(core.load(here/'overlay/source.json')['members'])")
    dry=replace(dry,"t['nonzero_exits']==t['unreturned_tools']==0","t['nonzero_exits']==1 and t['unreturned_tools']==0")
    dry=replace(dry,'result=dict(fixture=True',"""from journal import Journal
log=Journal(vm/'mock.sqlite3')
scope=core.load(here/'scope.json')
assert not log.pending() and log.head()['posts']==scope['previous_posts']+2
assert log.head()['tools']==scope['previous_tools']+1
assert log.head()['point']==core.load(vm/'boundary-1.json')['point']
assert {item['code'] for item in log.outbox()}=={'TOOL_ERROR','METER_WARNING'}
assert core.load(vm/'boundary-1.json')['outcome']['exit']==1
assert 'import_error' in core.load(vm/'boundary-1.json')['outcome']['signals']
log.close()
assert core.load(vm/'result-1.json')['booked_micro']>42000000
assert meter['pair_guard_micro']>300000000 and meter['slot_guard_micro']>48000000
assert not list((here/'attempts').iterdir())
result=dict(fixture=True""")
    put('dry_review.py',dry)
    review=section(body('review.py'),'    first=9890007','    maximum=start=',"""    scope=core.load(here/'scope.json')
    first=scope['previous_carry_micro']
    issued=scope['previous_usage_micro']
    slot_total=scope['previous_slot_micro']
""")
    review=review.replace("<=b['input_bytes']+4096","<=1000000").replace(" and meter['pair_guard_micro']<=300000000"," and meter['policy']=='meter_only_v1'")
    review=review.replace("('slot_budget','pair_budget','request_cap','input_cap','max_tokens')","('input_cap','max_tokens')").replace('budget_stopped','transport_stopped')
    review=review.replace("in ('A','B')","=='B'")
    review=section(review,"        if vm.name=='A':",'        print({k:v','')
    review=replace(review,"source='gateway',billing=", "source='gateway',meter_warning=b.get('meter_warning'),billing=")
    put('review.py',review)
    independent=section(body('independent.py'),"    prior=h.parent/'gcd-redo'",'    previous=None',"""    scope=read(h/'scope.json')
    grant=read(h/'owner-explore.json')
    limits=read(p/'limits.json')
    assert grant['policy']==scope['policy']==limits['meter']=='meter_only_v1'
    assert all(d[k] is None for d in [grant,scope,limits] for k in ('single_cny','slot_cny','pair_cny'))
    assert limits['total'] is limits['pilot'] is None and limits['independent_slot_cap'] is False
    ancestor=read(h.parents[1]/'p12'/scope['parent']/'B/budget.json')
    assert not ancestor['pending_requests'] and ancestor['inflight_micro']==0
    carry=ancestor['pair_guard_micro']-ancestor['usage_guard_micro']
    slot_book=ancestor['slot_usage_micro']
""")
    independent=independent.replace('settled_usage_only',POLICY).replace('budget_stopped','transport_stopped')
    independent=section(independent,"        if row['single_ceiling_micro']>42000000:","        return None","")
    independent=replace(independent,"0<a+b+c<=row['input_limit']","0<a+b+c<=1000000")
    independent=replace(independent,"==unit<=row['charge_ceiling_micro']","==unit")
    independent=replace(independent,"        assert row['prior_pair_guard_micro']+unit<=limit","""        assert row['meter_warning']==('estimate_exceeded' if a+b+c>row['input_limit'] else None)
        assert row['pair_overrun_micro']==0 and row['pair_reached'] is False
        assert row['estimate_low_micro']==int((D(28*a+35*b+140*d)+D('1.4')*c).to_integral_value(rounding='ROUND_CEILING'))
        assert row['estimate_high_micro']==unit""")
    independent=independent.replace("==meter['pair_guard_micro']<=limit","==meter['pair_guard_micro']")
    independent=independent.replace("('slot_budget','pair_budget','max_tokens','input_cap','request_cap')","('max_tokens','input_cap')")
    independent=section(independent,"    old=h.parent/'gcd-B-delivery/attempts'",'    proof=dict(','''    scope=read(h/'scope.json')
    p,=(h/'attempts').glob('*-B-*')
    assert source['identity']['attempt']!=p.name
    assert read(p/'restored.json')['restored']==source['members']
    assert read(p/'restored.json')['temporary']==source['temporary_digests']==scope['temporary_digests']
    assert read(p/'start.json')['notice_sha256']==sha(scope['notice'].encode())
    assert not set(read(h/'ancestors.json')['legacy'])&bodies
    import sqlite3
    con=sqlite3.connect((h.parent/'CO55-B.sqlite3').as_uri()+'?mode=ro',uri=True)
    issued=con.execute('SELECT seq,body,receipt FROM requests ORDER BY seq').fetchall()
    assert issued==[(scope['previous_posts']+i,read(p/f'post-{i}.json')['body_sha256'],file_digest(p/f'response-{i}.json')) for i in range(1,b['posts']+1)]
    cuts=con.execute('SELECT tool,point,rc FROM checkpoints ORDER BY tool').fetchall()
    assert len(cuts)==b['finished']
    details=[json.loads(line) for line in (p/'private-tools.jsonl').read_text().splitlines()]
    for i,(num,point,rc) in enumerate(cuts,1):
        rec=read(h/'B'/f'boundary-{i}.json')
        assert num==scope['previous_tools']+i and point==rec['point'] and rc==rec['outcome']['exit']==details[2*i-1]['exit']
        assert file_digest(p/'recovery/temporary'/f'{i}.json')==rec['outcome']['temporary']
    con.close()
''')
    put('independent.py',independent)
    put('restore.py',body('restore.py').replace('archive=root.parent/', 'archive=root.parents[1]/"p12"/'))

def tests(scope):
    # Reuse protocol tests, sourcing the new private client fixture only after it exists.
    raw=body('test_offline.py')
    raw=section(raw,'    def test_local_denial_no_connection','    def test_no_reservation_or_trimming','')
    raw=raw.replace("meter=SimpleNamespace(account=Account(),observe=lambda x:None)","meter=mock_meter(dst,Account())")
    raw=raw.replace("meter=SimpleNamespace(account=account,observe=lambda x:None)","meter=mock_meter(dst,account)")
    raw=raw.replace('"pair_budget"', 'None')
    raw=raw.replace('9890007',str(scope['previous_carry_micro'])).replace('274502248',str(scope['previous_usage_micro']))
    raw=raw.replace('269836736',str(scope['previous_slot_micro'])).replace('284392255',str(scope['previous_pair_micro']))
    raw=replace(raw,'class Replay(unittest.TestCase):',"""from host import Boundary
from journal import Journal
def mock_meter(dest,account):
    scope=core.load(here/'scope.json')
    log=Journal.create(dest/'mock.db',prior_posts=scope['previous_posts'],prior_tools=scope['previous_tools'])
    return SimpleNamespace(account=account,observe=lambda x:None,barrier=Boundary(log,scope))
class Replay(unittest.TestCase):""")
    put('test_offline.py',raw)
    x=body('test_shared.py').replace('Account, PAIR, MAX_OUT, BYTES','Account, MAX_OUT, BYTES\nPAIR=300_000_000  # historical test vector only')
    x=x.replace("'pair_budget'",'None').replace('"pair_budget"','None').replace("'request_cap'",'None').replace('"request_cap"','None')
    put('test_shared.py',x)
    put('authorize.py',(base/'grant.py').read_bytes())
    put('test_packed.py',(base/'packed_tests.py').read_bytes())

if __name__=='__main__':
    os.umask(0o077)
    with (here/'active.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        stage()
