"""Reconcile a durable delivery record without contacting a provider or relaunching a client.

The caller must hold both launcher locks. A pending delivery is never inferred to be
a local rejection. Only an exact, complete, existing receipt can close the entry.
"""
import fcntl
import hashlib
import json
from pathlib import Path
import re
import os

from pair_budget import require
if __package__:
    from .host import Boundary, MODEL, validate_scope
    from . import review
else:
    from host import Boundary, MODEL, validate_scope
    import review_budget as review


def read(path):
    require(not path.is_symlink() and path.stat().st_mode & 0o077==0, 'private_ledger')
    return json.loads(path.read_bytes())


def reconcile(log,scope,ledger):
    validate_scope(scope)
    hook=Boundary(log,scope)
    if not hook.reconcile_required():
        return 'CLEAR'
    number,body=log.pending()
    seq=number-scope['previous_posts']
    require(seq>0 and number==log.head()['posts']+1,'unmatched_sequence')
    source=ledger/f'post-{seq}.json'
    receipt=ledger/f'response-{seq}.json'
    if not (source.is_file() and receipt.is_file()):
        return 'RECONCILE'
    messages=set()
    used=scope['previous_usage_micro']
    slot=scope['previous_slot_micro']
    tools=[]
    for index in range(1,seq+1):
        post=read(ledger/f'post-{index}.json')
        path=ledger/f'response-{index}.json'
        row=read(path)
        require(row.get('status')==200 and row.get('sse') and row.get('stream_complete') is True
                and not row.get('stream_error') and not row.get('closed_reason')
                and row.get('observed')==MODEL and row.get('seq')==post.get('seq')==index
                and all(row.get(k)==v for k,v in post.items())
                and sorted(row['returned'])==sorted(tools)
                and row['finished_at']>=post['sent_at'] and row['message_sha256'] not in messages
                and re.fullmatch('[a-f0-9]{64}',row['response_sha256'])
                and re.fullmatch('[a-f0-9]{64}',row['message_sha256'])
                and (row['stop_reason']=='tool_use' or index==seq),
                'incomplete_or_unlinked')
        if index<seq:
            known=log.db.execute('SELECT body,receipt FROM requests WHERE seq=?',(scope['previous_posts']+index,)).fetchone()
            require(known==(row['body_sha256'],hashlib.sha256(path.read_bytes()).hexdigest()),'prior_receipt_changed')
        else:
            require(post['body_sha256']==body,'pending_digest')
        require(read(ledger/f'visible-{index}.json')['seq']==index,'missing_visible')
        review.verify(row,slot,used,scope['previous_carry_micro'])
        a,b=review.charges(row)
        used+=b
        slot+=a
        tools=row['tools']
        messages.add(row['message_sha256'])
    directory=os.open(ledger,os.O_RDONLY|os.O_DIRECTORY)
    try:
        for f in (source,receipt):
            with f.open('rb') as stream:os.fsync(stream.fileno())
        os.fsync(directory)
    finally:os.close(directory)
    state=hook.after_verified_response(receipt)
    if state=='RECORDED':log.incident('RECOVERED','verified-receipt:'+str(number))
    return state


if __name__=='__main__':
    import manage
    from .lineage import JOURNAL, STORE, Journal
    root=STORE/'gcd-B-metered'
    with (root/'active.lock').open('a') as local,(manage.BASE/'.lock').open('a') as global_lock:
        for f in (local,global_lock):fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        log=Journal(JOURNAL)
        try:
            if not log.pending():
                print('CLEAR')
            else:
                scope=read(root/'scope.json')
                binding=read(root/'B/binding.json')
                require(binding['run_id']==scope['slots'][0] and binding['mode']=='B'
                        and re.fullmatch(re.escape(binding['run_id'])+'-[a-f0-9]{12}',binding['attempt']),
                        'binding')
                print(reconcile(log,scope,root/'attempts'/binding['attempt']))
        finally:log.close()
