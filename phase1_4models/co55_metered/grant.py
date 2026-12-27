"""Bind a verified private deployment to an existing owner's instruction. Not self-authorization."""
import fcntl, os, subprocess, sys
import core, checks, receipts, manage
from checks import here,save
from lineage import PARENT, HISTORY, STORE, reconcile_parent, sha
from host import validate_scope, MODEL
from journal import POLICY, SLOT

def bind():
    assert __debug__ and not os.getenv('SSY_AUTH_FILE')
    assert not (here/'B').exists() and not list((here/'attempts').iterdir())
    core.verify()
    scope=core.load(checks.decision)
    validate_scope(scope)
    checks.verify_pins("B")
    current=reconcile_parent(scope)
    for name,pin in current['manifests'].items():
        assert sha(HISTORY/name/'FINAL_SHA256SUMS')==pin
    review=core.load(PARENT/'B/review.json')
    assert review['sealed'] and review['declined']['forwarded'] is False
    assert checks.read_closed_parent(scope)
    consent=core.load(here/'consent.json')
    direct=STORE/'owner-direction.txt'
    assert sha(direct)==consent['instruction_sha256']==sys.argv[1]
    assert consent['message']==direct.read_text() and consent['independent_review'] is False
    assert consent['authority']=='project_owner_direct' and consent['slot']==SLOT
    assert consent['policy']==POLICY and consent['model']==MODEL and consent['official'] is False
    assert consent['provider']=='ssy' and consent['training_use']=='evaluation_only'
    assert core.load(here/'dry1/closed.json')['requests']==2
    subprocess.run([sys.executable,'-B','-m','unittest','test_shared','test_offline','test_packed'],cwd=here,check=True)
    record={k:scope[k] for k in ('experiment','policy','provider','model','training_use','official','reserve_micro',
            'single_cny','slot_cny','pair_cny','workpoint','parent_manifest','source_manifest','paid_retries',
            'concurrency','previous_posts','previous_tools','previous_agent_seconds','remaining_seconds','consent_sha256')}
    record.update(approved=True,slot=SLOT,authority=consent['authority'],independent_review=False,
                  automatic_paid_retries=False,scope_sha256=sha(checks.decision),offline_pin=sha(here/'checked.json'))
    if not checks.grant_file.exists():save(checks.grant_file,record)
    else:assert core.load(checks.grant_file)==record
    checks.history('B')
    print('OWNER_DIRECT_METER_ONLY_BOUND')
if __name__=='__main__':
    with (here/'active.lock').open('a') as lock,(manage.BASE/'.lock').open('a') as global_lock:
        for f in (lock,global_lock):fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        bind()
