"""Private broker extension. Stage adjacent to the verified launcher, never in the guest."""
from pathlib import Path
import base64
import hashlib
import json
import os
import re
from decimal import Decimal

import core
import manage
from pair_budget import require
if __package__:
    from .journal import Journal, SLOT
    from .host import Boundary, MODEL, validate_scope
else:
    from journal import Journal, SLOT
    from host import Boundary, MODEL, validate_scope

HERE = Path(__file__).resolve().parent
HISTORY = core.ROOT / 'evidence/p12'
PARENT = HISTORY / 'gcd-B-handoff'
STORE = core.ROOT / 'evidence/p13'
JOURNAL = STORE / 'CO55-B.sqlite3'
read = core.load


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def posted(ledger):
    rows = []
    n = len(list(ledger.glob('post-*.json')))
    require(n and (ledger / 'end.json').is_file(), 'unclosed_ancestor')
    allowed = {f'response-{i}.json' for i in range(1, n+2)}
    require(all(f.name in allowed for f in ledger.glob('response-*.json')), 'orphan')
    for i in range(1, n+1):
        post = read(ledger / f'post-{i}.json')
        row = read(ledger / f'response-{i}.json')
        require(row['seq']==post['seq']==i and row.get('status')==200
                and row.get('stream_complete') is True and not row.get('stream_error')
                and row.get('observed')==MODEL and row.get('usage')
                and row['body_sha256']==post['body_sha256']
                and row.get('message_sha256') and row.get('response_sha256')
                and row.get('finished_at',0) >= post['sent_at'], 'unresolved_receipt')
        rows.append(row)
    last = ledger/f'response-{n+1}.json'
    if last.is_file():
        r=read(last)
        require('sent_at' not in r and 'status' not in r and r.get('closed_reason')
                and not (ledger/f'post-{n+1}.json').exists(), 'ambiguous_final')
    return rows


def inventory():
    """Check every actual POST, including separate official ledgers, for anti-replay."""
    legacy = set()
    seen = set()
    original = [manage.previous(key)[0] for key in ('probe-CO55', core.SLOTS[0]['run_id'], SLOT)]
    require(set(original)=={p for p in manage.BASE.iterdir() if p.is_dir()}, 'official_history')
    chain = read(PARENT/'chain.json')
    segments = chain['parts']
    expected = {HISTORY / item['directory'].split('/')[0] for item in segments}
    live = {p.parent.parent for p in HISTORY.glob('*/attempts/*-B-*') if p.is_dir()}
    require(live == expected and not list(STORE.glob('*/attempts/*-B-*')), 'newer_B')
    def include(rows):
        for r in rows:
            legacy.add(r['body_sha256'])
            if r.get('client_sha256'):
                legacy.add(r['client_sha256'])
    for folder in original:
        include(posted(folder))
    manifests = {}
    totals = [0,0,Decimal(0)]
    for item in segments:
        trial = HISTORY / item['directory']
        root = trial.parent
        require(root.resolve().parent==HISTORY, 'path')
        manifests[root.name] = sha(root/'FINAL_SHA256SUMS')
        info = read(trial/'review.json')
        ledger = root/'attempts'/read(trial/'binding.json')['attempt']
        rows = posted(ledger)
        balance = read(trial/'budget.json')
        require(balance['final_meter_observed'] and not balance['inflight_micro']
                and not balance.get('pending_requests') and not balance.get('slot_inflight_micro')
                and read(root/'independent.json')['verified'], 'unresolved_ancestor')
        require(len(rows)==info['gateway_posts']==item['gateway_posts'] and
                info['agent_seconds']==item['agent_seconds'] and
                info['tool_events']==item['tool_events'], 'segment_stats')
        include(rows)
        if trial.name=='B':
            require(info['checkpoints']==0 and read(ledger/'start.json')['run_id']==SLOT,
                    'protocol_clock')
            totals[0]+=len(rows)
            totals[1]+=info['tool_events']
            totals[2]+=Decimal(str(info['agent_seconds']))
            seen.update(r['body_sha256'] for r in rows)
    stats=chain['B']
    require(totals==[stats['gateway_posts'],stats['tool_events'],Decimal(str(stats['agent_seconds']))]
            and len(seen)==totals[0] and totals[2]<57600, 'parent_totals')
    index=read(PARENT/'extracted/index.json')
    boundary=read(PARENT/'B'/('boundary-%d.json'%segments[-1]['tool_events']))
    point=index['point']
    require(index['boundary']==boundary and boundary['point']==point and
            boundary['completed_requests']==segments[-1]['gateway_posts'] and not boundary['in_flight']
            and sha(PARENT/'extracted/work.point')==sha(PARENT/'from-disk/work.point')==point
            and read(PARENT/'from-disk/index.json')==index, 'workpoint')
    ident=index['identity']
    require(ident['input_sha256']==core.SLOTS[1]['user_prompt_sha256'] and
            ident['run_id']==SLOT and ident['attempt']==boundary['attempt'] and
            ident['route']=='CO55' and ident['effort']=='high' and
            ident['commit']==core.plan.PIN and ident['canonical_model']==core.SLOTS[1]['canonical_model'],
            'work_identity')
    return dict(posts=totals[0],tools=totals[1],point=point,seconds=float(totals[2]),
                legacy=sorted(legacy),manifests=manifests)


def sources():
    index = read(PARENT/'extracted/index.json')
    seed=read(PARENT/'overlay/source.json')
    restored=read(PARENT/'attempts'/index['identity']['attempt']/'restored.json')
    data=read(PARENT/'extracted/work.point')
    require(seed['temporary_digests']==restored['temporary'] and
            set(seed['temporary'])==set(restored['temporary']) and
            seed['members']==restored['restored']==index['members'] and
            index['members']=={k:hashlib.sha256(base64.b64decode(v,validate=True)).hexdigest()
                              for k,v in data['files'].items()},'workspace_lineage')
    origins={}
    for k,encoded in seed['temporary'].items():
        require(k.startswith('tmp/') and '..' not in k and '*' not in k,'temporary_name')
        digest=hashlib.sha256(base64.b64decode(encoded,validate=True)).hexdigest()
        candidates=[p for p in HISTORY.glob('gcd-B-*/observed-*/'+k)
                    if p.is_file() and not p.is_symlink() and sha(p)==digest]
        require(digest==restored['temporary'][k] and candidates,'temporary_origin')
        origins[k]=str(sorted(candidates)[0].relative_to(HISTORY))
    require(data['identity']==index['identity'] and data['progress']['completed_tools']==index['boundary']['tool'],
            'state')
    return dict(index,point_sha256=index['point'],progress=data['progress'],temporary=seed['temporary'],
                temporary_digests=restored['temporary'],temporary_origins=origins,
                temporary_source='Previous restore and read-only last segment. Not a terminal tmp dump.')


def reconcile_parent(scope):
    validate_scope(scope)
    current=inventory()
    require(read(HERE/'ancestors.json')==current and
            (current['posts'],current['tools'],current['point'],current['seconds'])==
            (scope['previous_posts'],scope['previous_tools'],scope['workpoint'],scope['previous_agent_seconds'])
            and scope['parent_manifest']==current['manifests'][PARENT.name]
            and sha(HERE/'overlay/source.json')==scope['source_manifest'] and
            sha(HERE/'overlay/source.point')==current['point'], 'parent_changed')
    return current


def initialize_at_launch(scope):
    """Caller holds both the global exclusive lock and the private runtime lock."""
    current=reconcile_parent(scope)
    token=STORE/'journal-initialized.json'
    if not JOURNAL.exists():
        require(not token.exists() and not (HERE/'B').exists(), 'rebuild_from_ledgers_required')
        log=Journal.create(JOURNAL,prior_posts=current['posts'],prior_tools=current['tools'],
                           prior_point=current['point'],past_bodies=current['legacy'])
        log.close()
        with token.open('x') as f:
            json.dump(dict(source=sha(HERE/'ancestors.json'),policy=scope['policy']),f)
            f.flush()
            os.fsync(f.fileno())
        sync(STORE)
    require(read(token)==dict(source=sha(HERE/'ancestors.json'),policy=scope['policy']), 'journal_identity')
    log=Journal(JOURNAL)
    try:
        bound=Boundary(log,scope)
        require(not bound.reconcile_required(), 'unknown_post')
        require(log.head()=={k:current[k] for k in ('posts','tools','point')}
                and not log.db.execute('SELECT 1 FROM requests').fetchone()
                and [x[0] for x in log.db.execute('SELECT body FROM legacy ORDER BY body')]==current['legacy']
                and log.db.execute('PRAGMA integrity_check').fetchall()==[('ok',)], 'journal_history')
    finally:
        log.close()
