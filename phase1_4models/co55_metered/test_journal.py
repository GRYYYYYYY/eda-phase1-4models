from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
import unittest

from .journal import Journal

def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()

class HostBoundary(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.file = Path(self.directory.name)/'host.sqlite'
        self.j = Journal.create(self.file,prior_posts=222,prior_tools=285,prior_point=sha('good'),
                                past_bodies=[sha('historic')])

    def tearDown(self):
        self.j.close()
        self.directory.cleanup()

    def restart(self):
        self.j.close()
        self.j = Journal(self.file)

    def test_cannot_overwrite_or_recreate(self):
        with self.assertRaises(FileExistsError):
            Journal.create(self.file, prior_posts=0, prior_tools=0)
        with self.assertRaises(ValueError):
            Journal(self.file.with_suffix('.missing'))
        self.assertEqual(self.j.head()['posts'],222)

    def test_legacy_and_gap(self):
        self.assertEqual(self.j.begin(222,sha('different')),'ALREADY_RECORDED')
        self.assertEqual(self.j.begin(223,sha('historic')),'DUPLICATE_BODY')
        with self.assertRaises(ValueError):
            self.j.begin(224,sha('x'))
        self.assertIsNone(self.j.pending())

    def test_crash_unknown_no_replay(self):
        b=sha('new')
        self.assertEqual(self.j.begin(223,b),'SEND_ONCE')
        self.restart()
        self.assertEqual(self.j.pending(),(223,b))
        self.assertEqual(self.j.begin(223,b),'RECONCILE')
        self.assertEqual(self.j.begin(224,sha('next')),'RECONCILE')
        with self.assertRaises(ValueError):
            self.j.settle(223,sha('other'),sha('receipt'))
        with self.assertRaises(ValueError):
            self.j.after_tool(286,sha('bad'),1)
        self.assertEqual(self.j.settle(223,b,sha('receipt')),'RECORDED')
        self.assertEqual(self.j.settle(223,b,sha('receipt')),'ALREADY_RECORDED')
        self.restart()
        self.assertEqual(self.j.begin(223,b),'ALREADY_RECORDED')
        self.assertEqual(self.j.begin(224,b),'DUPLICATE_BODY')
        self.assertEqual(self.j.begin(224,sha('next')),'SEND_ONCE')
        with self.assertRaises(sqlite3.IntegrityError):
            self.j.settle(224,sha('next'),sha('receipt'))
        self.assertEqual(self.j.pending()[0],224)

    def test_negative_confirmation_does_not_trigger_send(self):
        self.j.begin(223,sha('body'))
        with self.assertRaises(ValueError):
            self.j.confirm_local_rejection(223,sha('wrong'),sha('local proof'))
        self.j.confirm_local_rejection(223,sha('body'),sha('local proof'))
        self.assertEqual(self.j.head()['posts'],222)
        self.assertIsNone(self.j.pending())

    def test_concurrent_callers(self):
        start=Barrier(2)
        def worker(i):
            j=Journal(self.file)
            try:
                start.wait(timeout=5)
                return j.begin(223,sha(str(i)))
            finally:
                j.close()
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(worker,[1,2])), ['SEND_ONCE','RECONCILE'])

    def test_quick_error_has_checkpoint_and_notice(self):
        self.j.after_tool(286,sha('new'),1)
        self.restart()
        self.assertEqual(self.j.after_tool(286,sha('new'),1),'ALREADY_RECORDED')
        self.assertEqual(len(self.j.outbox()),1)
        err=self.j.outbox()[0]
        self.assertEqual(err['code'],'TOOL_ERROR')
        self.assertEqual(err['last_good_point'],sha('new')[:12])
        self.assertEqual(self.j.begin(223,sha('new')),'SEND_ONCE')

    def test_failed_snapshot_keeps_last_and_refuses_rollback(self):
        self.j.after_tool(286,None,17)
        self.assertEqual(self.j.head()['point'],sha('good'))
        self.assertEqual([e['code'] for e in self.j.outbox()],['CHECKPOINT_FAILED','TOOL_ERROR'])
        self.j.after_tool(287,sha('better'),0)
        with self.assertRaises(ValueError):
            self.j.after_tool(286,sha('older'),1)
        self.assertEqual(self.j.head()['point'],sha('better'))

    def test_delivery_requires_ack_and_never_reposts(self):
        secret = 'do-not-log-diagnostic'
        self.j.incident('NO_PROGRESS',secret)
        self.j.incident('NO_PROGRESS',secret)
        def broken(e):
            raise TimeoutError()
        self.j.deliver(broken)
        self.j.deliver(lambda event: None)
        self.restart()
        self.assertNotIn(secret,json.dumps(self.j.outbox()))
        self.assertEqual(len(self.j.outbox()),1)
        seen=[]
        def good(e):
            seen.append(e['id'])
            return True
        self.j.deliver(good)
        self.j.deliver(good)
        self.assertEqual(len(seen),1)
        self.assertEqual(self.j.outbox(),[])
        self.assertEqual(self.j.head()['posts'],222)
        self.assertIsNone(self.j.pending())
