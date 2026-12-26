"""Replay hashed B receipts locally. No inference requests, credentials or prompt data."""
import json
from pathlib import Path
from .verified import Account
from pair_budget import KEYS

def read(p):
    return json.loads(p.read_bytes())

def compare(d):
    scope=read(d/'scope.json')
    directory=d/'attempts'/read(d/'B/binding.json')['attempt']
    n=len(list(directory.glob('post-*.json')))
    count=0
    output=0
    previous=None
    assert read(d/'independent.json')['verified']
    for i in range(1,n+2):
        r=read(directory/f'response-{i}.json')
        assert r['seq']==i
        limit=None
        if r['anchor_seq'] is not None:
            assert previous['context_sha256']==r['prefix_sha256'] and previous['seq']==i-1==r['anchor_seq']
            assert previous['observed']=='anthropic/claude-opus-5.5' and previous['stream_complete']
            assert previous['stop_reason']=='tool_use' and sorted(r['returned'])==sorted(previous['tools'])
            used=sum(previous['usage'][k] for k in KEYS[:3])
            assert used==r['anchor_input'] and r['history_output']==output-previous['usage']['output_tokens']
            limit=used+r['history_output']+r['suffix_bytes']
        a=Account()
        a.snapshot(r['prior_guard_micro'],r['prior_pair_guard_micro'])
        why,row=a.offer(r['input_bytes'],r['max_output'],limit)
        assert row['charge_ceiling_micro']==row['single_ceiling_micro']==r['single_ceiling_micro']
        if i>n:
            assert 'sent_at' not in r and not (directory/f'post-{i}.json').exists()
            return dict(directory=d.name,paid=n,verified_prefixes=count,previous_denial=r['closed_reason'],
                        new_denial=why,upper_micro=row['charge_ceiling_micro'],remaining_micro=300000000-r['prior_pair_guard_micro'])
        assert why is None and 0<r['booked_micro']<=row['charge_ceiling_micro']
        assert sum(r['usage'][k] for k in KEYS[:3])<=row['input_limit']
        output+=r['usage']['output_tokens']
        count+=int(limit is not None)
        previous=r

if __name__=='__main__':
    assert __debug__
    base=Path(__file__).resolve().parents[1]/'evidence/p12'
    result=[compare(base/name) for name in ('gcd-B-route','gcd-B-finish')]
    assert sum(x['paid'] for x in result)==126 and result[-1]['new_denial'] is None
    print(json.dumps(result,indent=2))
