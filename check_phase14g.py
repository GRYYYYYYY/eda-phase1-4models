"""Recompute published aggregate checks without touching an evaluator or private ledger."""
from pathlib import Path
import csv
import hashlib
import json
import math


ROOT = Path(__file__).resolve().parent / 'docs' / 'phase1_4g'


def rows(name):
    with (ROOT / name).open(encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


def main():
    if not __debug__:
        raise SystemExit('Run without -O')
    data = json.loads((ROOT / 'summary.json').read_text(encoding='utf-8'))
    for name, digest in data['files'].items():
        assert Path(name).name == name
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
    runs = rows('cli_runs.csv')
    assert len(runs) == 7
    total = {key: sum(int(r[key]) for r in runs)
             for key in ['received', 'read', 'refused', 'mock', 'settled', 'intents', 'real', 'pending']}
    assert total == data['totals']
    assert total['real'] == total['pending'] == 0
    assert total['received'] == total['mock'] + total['refused']
    assert total['mock'] == total['settled'] == total['intents'] == 540
    pairs = [r for r in runs if r['kind'] == 'paired']
    assert {r['arm'] for r in pairs} == {'A', 'B'} and len(pairs) == 2
    for r in pairs:
        assert int(r['settled']) == int(r['received']) == 260
        assert 3214822 <= int(r['bytes_240']) <= int(r['max_bytes']) <= 4194304
        assert int(r['one']) + 2*int(r['two']) == int(r['tools']) == int(r['carried']) == 269
        assert int(r['two']) == 10 and int(r['nonzero']) == 14
        assert r['last'] == 'end_turn' and r['preview_count'] == '1' and int(r['cache_moves']) > 0
    failures = [r for r in runs if r['source'] == 'injected']
    assert sorted(int(r['turn']) for r in failures) == [1, 4]
    for r in failures:
        assert int(r['mock']) == 4 and int(r['read']) == 5 and r['reason'] == 'tool_link'
        assert int(r['received']) > 5 and int(r['refused']) == int(r['received']) - 4
    wait, = [r for r in runs if r['kind'] == 'wait']
    assert float(wait['hold_s']) >= 331 and float(wait['tool_time_s']) >= 1870
    assert int(wait['notices']) >= 62 and wait['replayed'] == '0'
    faults = rows('expiry.csv')
    assert len(faults) == 5 and sum(r['expected'] == 'True' for r in faults) == 1
    for r in faults:
        assert r['old_full'] == r['old_local'] == 'True'
        assert r['new_full'] == r['new_local'] == r['expected'] == r['independent']
    matrix = rows('mutations.csv')
    assert len(matrix) == 28
    for r in matrix:
        allowed = r['expected'] == 'allow'
        assert (r['new'] == 'allow') == (r['independent'] == 'allow') == allowed
        assert int(r['mock']) == int(r['posts']) == int(allowed) and int(r['after_restart']) == 0
    times = data['performance']['pairs']
    assert len(times) == 3 and all(x > y for x, y, z in times)
    assert math.isclose(data['performance']['speedup'],
                        sum(x for x, y, z in times) / sum(y for x, y, z in times))
    assert data['incident'] == 'UNKNOWN' and data['verdict'] == 'BLOCKED'
    stop = {r['case']: r for r in rows('stop_cases.csv')}
    assert all(row['real'] == '0' for row in stop.values())
    assert {k for k, v in stop.items() if v['expected_match'] == 'False'} == {
        'temporary_RO_next', 'temporary_RO_prior', 'impossible_clear'}
    assert stop['temporary_RO_next']['in_memory_delta'] == '1'
    assert stop['temporary_RO_prior']['retry'] == 'replay'
    assert float(stop['impossible_clear']['elapsed_s']) < 0.001
    assert stop['impossible_clear']['seal'] == stop['impossible_clear']['independent'] == 'allow'
    print('Two blockers reproduced in isolation. Do not authorize a paid pair.')
    print('F cause UNKNOWN. G', data['verdict'])
    print('CLI received', total['received'], 'local', total['mock'], 'real', total['real'])
    print('A and B verified in aggregate, 260 each, 269 tools each')
    print('4 changed expiry controls rejected, 1 valid control accepted')
    print('28 adapter cases, 3 paired CPU comparisons')


if __name__ == '__main__':
    main()
