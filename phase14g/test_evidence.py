"""Local, generated histories. No socket, CLI, account or runner required."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from . import firstfault, sequence, profiling


def digest(data):
    return sha256(data).hexdigest()


def history(n):
    messages = [dict(role='user', content='fixture')]
    records = []
    saved = []
    for i in range(1, n + 1):
        label = f'test-{i}'
        key = digest(label.encode())
        records.append(dict(stop_reason='tool_use', tools=[key],
                            commands={key: digest(b'unit')}, results=saved))
        tool = dict(type='tool_use', id=label, name='mcp__eda__run', input=dict(command='unit'))
        response = dict(type='tool_result', tool_use_id=label, content='ok')
        messages.append(dict(role='assistant', content=[tool]))
        messages.append(dict(role='user', content=[response]))
        saved = [dict(tool=key, error=False, result=digest(b'"ok"'))]
    return messages, records, saved


class HistoryTests(unittest.TestCase):
    def test_every_prefix_and_first_mismatch(self):
        turns, records, expected = history(239)
        for i in range(1, 239):
            self.assertEqual(firstfault.tool_returns(turns[:2*i+1], records[:i]), records[i]['results'])
        self.assertEqual(firstfault.tool_returns(turns, records), expected)
        for i in [239, 120, 1]:
            turns[2*i]['content'].append(dict(type='private_sentinel', text='private_sentinel'))
            with self.assertRaises(firstfault.Fault) as exc:
                firstfault.tool_returns(turns, records)
            info = exc.exception.detail
            self.assertEqual((str(exc.exception), info['turn'], info['message'], info['block']),
                             ('tool_count', i, 2*i+1, 2))
            self.assertEqual(info['predicate'], 'extra_user_block')
            self.assertNotIn('private_sentinel', json.dumps(info))

    def test_last_host_binding_is_separate(self):
        turns, records, host = history(2)
        turns[-1]['content'][0]['content'] = 'altered'
        observed = firstfault.tool_returns(turns, records)
        self.assertNotEqual(observed, host)
        with self.assertRaises(firstfault.Fault) as exc:
            firstfault.host_mismatch(turns, 2, observed[0], host[0], records)
        self.assertEqual(exc.exception.detail['predicate'], 'content_digest')
        self.assertEqual(exc.exception.detail['turn'], 2)

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            firstfault.record(root, dict(reason='tool_link', inbound=240))
            path = root / 'g1' / 'first.json'
            before = path.read_bytes()
            retry = firstfault.record(root, dict(reason='already_closed', inbound=241))
            self.assertTrue(firstfault.closed(root))
            self.assertEqual(before, path.read_bytes())
            self.assertFalse(retry['primary'])
            self.assertEqual(json.loads(before)['event_index'], 1)


class FixtureTests(unittest.TestCase):
    def test_declared_tool_counts(self):
        plan = json.loads(Path(__file__).with_name('expectations.json').read_text())
        count = 0
        for n in range(1, 261):
            wire = sequence.reply(n, 'fixture')
            events = [json.loads(s[6:]) for s in wire.splitlines() if s.startswith(b'data: ')]
            calls = [e for e in events if e.get('content_block', {}).get('type') == 'tool_use']
            self.assertEqual(len(calls), 0 if n == 260 else 1 + int(n in plan['double_turns']))
            self.assertEqual(events[-2]['delta']['stop_reason'], 'end_turn' if n == 260 else 'tool_use')
            count += len(calls)
        self.assertEqual(count, 269)

    def test_intersection(self):
        rows = [dict(start=1, end=4), dict(start=2, end=6), dict(start=7, end=8)]
        stats = profiling.timeline(rows)
        self.assertEqual((stats['union'], stats['serial'], stats['gap'], stats['overlap']),
                         (6, 8, 1, 2))


class RejectionLatchTests(unittest.TestCase):
    def test_fallback_blocks_new_and_cached_work(self):
        from types import SimpleNamespace
        from . import failstop
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            events = root / 'events'
            events.mkdir()
            lock = events / 'lock'
            with lock.open('a') as handle:
                failstop.tool_admission(root)
                self.assertFalse(failstop.lock_denied(handle))
                book = SimpleNamespace(lock=handle, blocked=False)
                failstop.latch(book)
                self.assertTrue(book.blocked)
            with lock.open('a') as reopened:
                self.assertTrue(failstop.lock_denied(reopened))
                with self.assertRaises(failstop.Stopped):
                    failstop.tool_admission(root)

    def test_missing_lock_with_identity_and_partial_journal(self):
        from . import failstop
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for path in ['g1.inflight', 'g1', 'events/identity']:
                p = root / path
                p.parent.mkdir(exist_ok=True)
                p.touch()
                with self.assertRaises(failstop.Stopped):
                    failstop.tool_admission(root)
                p.unlink()
