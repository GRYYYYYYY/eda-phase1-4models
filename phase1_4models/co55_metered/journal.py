"""Durable pre-POST deduplication and redacted incident outbox on the trusted host.

One local journal shared across *all* continuations of the same GCD B lineage.
No credential, command text, chat content or request body goes into this file.
The private broker owns authorization, request validation, I/O and reconciliation.
"""
from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import sqlite3
import time

POLICY = 'meter_only_v1'
SLOT = 'p1v2-gcd-CO55-r1-B'
ACTIONS = {
    'TOOL_ERROR': 'inspect_and_return_tool_result',
    'CHECKPOINT_FAILED': 'preserve_previous_and_repair_capture',
    'NO_PROGRESS': 'inspect_process_io_and_lock',
    'METER_WARNING': 'check_estimate_offline',
    'REQUEST_UNCERTAIN': 'reconcile_before_post',
    'PROVIDER_ERROR': 'inspect_delivery_before_retry',
    'INPUT_TOO_LARGE': 'preserve_state_and_check_transport',
    'RECOVERED': 'continue_existing_work',
    'NEEDS_OWNER': 'report_blocker_preserve_state',
    'FINISHED': 'verify_sealed_result',
}

def _digest(s):
    if not isinstance(s, str) or not re.fullmatch('[0-9a-f]{64}', s):
        raise ValueError('expected sha256')
    return s

def _index(n):
    if type(n) is not int or n < 0:
        raise ValueError('invalid counter')
    return n

class Journal:
    """Persist SEND_ONCE before any transport operation. A restart never implies a retry."""

    @classmethod
    def create(cls, path, *, prior_posts, prior_tools, prior_point=None, past_bodies=()):
        # Call once from the *verified* parent, holding the existing launch lock.
        path = Path(path)
        if prior_point is not None:
            _digest(prior_point)
        _index(prior_posts)
        _index(prior_tools)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        db = sqlite3.connect(path)
        try:
            db.execute('PRAGMA synchronous=FULL')
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE head(slot TEXT PRIMARY KEY, policy TEXT, posts INTEGER, tools INTEGER, point TEXT);
                CREATE TABLE legacy(body TEXT PRIMARY KEY);
                CREATE TABLE requests(seq INTEGER PRIMARY KEY, body TEXT UNIQUE NOT NULL, receipt TEXT UNIQUE);
                CREATE UNIQUE INDEX one_pending ON requests((1)) WHERE receipt IS NULL;
                CREATE TABLE not_sent(seq INTEGER, body TEXT, proof TEXT UNIQUE NOT NULL);
                CREATE TABLE checkpoints(tool INTEGER PRIMARY KEY, point TEXT, rc INTEGER);
                CREATE TABLE incidents(id TEXT PRIMARY KEY, stamp INTEGER, code TEXT, tool INTEGER, point TEXT,
                                       delivered INTEGER DEFAULT 0);
            """)
            db.execute('INSERT INTO head VALUES(?,?,?,?,?)',
                       (SLOT, POLICY, prior_posts, prior_tools, prior_point))
            db.executemany('INSERT OR IGNORE INTO legacy VALUES(?)',
                           ((_digest(x),) for x in past_bodies))
            db.commit()
        finally:
            db.close()
        return cls(path)

    def __init__(self, path):
        path = Path(path)
        if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
            raise ValueError('private existing host journal required')
        self.db = sqlite3.connect(path.resolve().as_uri()+'?mode=rw', uri=True, isolation_level=None)
        self.db.execute('PRAGMA synchronous=FULL')
        if self.db.execute('SELECT slot,policy FROM head').fetchall() != [(SLOT, POLICY)]:
            self.close()
            raise ValueError('wrong journal')

    def close(self):
        self.db.close()

    @contextmanager
    def _write(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def head(self):
        p, t, s = self.db.execute('SELECT posts,tools,point FROM head').fetchone()
        return dict(posts=p, tools=t, point=s)

    def pending(self):
        return self.db.execute('SELECT seq,body FROM requests WHERE receipt IS NULL').fetchone()

    def begin(self, seq, body):
        """Only the exact string SEND_ONCE permits the caller's single already-authorized POST."""
        _index(seq)
        _digest(body)
        with self._write():
            if self.pending():
                return 'RECONCILE'
            if seq <= self.head()['posts']:
                return 'ALREADY_RECORDED'
            if seq != self.head()['posts'] + 1:
                raise ValueError('gap')
            if self.db.execute('SELECT 1 FROM legacy WHERE body=? UNION SELECT 1 FROM requests WHERE body=?',
                               (body,body)).fetchone():
                return 'DUPLICATE_BODY'
            self.db.execute('INSERT INTO requests VALUES(?,?,NULL)', (seq,body))
            return 'SEND_ONCE'

    def settle(self, seq, body, receipt):
        """After validation and durable storage of the full request-specific evidence only."""
        _index(seq)
        _digest(body)
        _digest(receipt)
        with self._write():
            existing = self.db.execute('SELECT body,receipt FROM requests WHERE seq=?',(seq,)).fetchone()
            if existing == (body,receipt):
                return 'ALREADY_RECORDED'
            if self.pending() != (seq,body):
                raise ValueError('request mismatch')
            self.db.execute('UPDATE requests SET receipt=? WHERE seq=?', (receipt,seq))
            self.db.execute('UPDATE head SET posts=?', (seq,))
            return 'RECORDED'

    def confirm_local_rejection(self, seq, body, proof):
        """Host reconciliation ONLY, with durable evidence of no forwarding. Never on timeout."""
        _index(seq)
        _digest(body)
        _digest(proof)
        with self._write():
            if self.pending() != (seq,body):
                raise ValueError('request mismatch')
            self.db.execute('INSERT INTO not_sent VALUES(?,?,?)', (seq,body,proof))
            self.db.execute('DELETE FROM requests WHERE seq=? AND receipt IS NULL', (seq,))

    def _emit(self, code, source):
        if code not in ACTIONS or not isinstance(source,str) or not source:
            raise ValueError('invalid incident')
        head = self.head()
        ident = hashlib.sha256(json.dumps([SLOT,code,source]).encode()).hexdigest()
        self.db.execute('INSERT OR IGNORE INTO incidents(id,stamp,code,tool,point) VALUES(?,?,?,?,?)',
                        (ident,int(time.time()),code,head['tools'],head['point']))
        return ident

    def incident(self, code, source):
        """Use one stable source per incident. Never use secrets even as source identifiers."""
        with self._write():
            return self._emit(code,source)

    def after_tool(self, tool, point, rc):
        """After the existing host/guest boundary verified a point (or failed, point=None)."""
        _index(tool)
        if point is not None:
            _digest(point)
        if type(rc) is not int:
            raise ValueError('invalid exit')
        with self._write():
            old = self.db.execute('SELECT point,rc FROM checkpoints WHERE tool=?',(tool,)).fetchone()
            if old == (point,rc):
                return 'ALREADY_RECORDED'
            if self.pending() or tool != self.head()['tools']+1:
                raise ValueError('unsettled or changed tool boundary')
            self.db.execute('INSERT INTO checkpoints VALUES(?,?,?)',(tool,point,rc))
            self.db.execute('UPDATE head SET tools=?, point=COALESCE(?,point)',(tool,point))
            if point is None:
                self._emit('CHECKPOINT_FAILED',f'boundary:{tool}')
            if rc != 0:
                self._emit('TOOL_ERROR',f'boundary:{tool}')
            return 'RECORDED'

    def outbox(self):
        rows = self.db.execute('SELECT id,stamp,code,tool,point FROM incidents WHERE delivered=0 ORDER BY rowid')
        return [dict(id=i, timestamp=t, code=c, action=ACTIONS[c], tool=n,
                     last_good_point=(p[:12] if p else None), slot=SLOT) for i,t,c,n,p in rows]

    def acknowledge(self, ident):
        with self._write():
            if not self.db.execute('UPDATE incidents SET delivered=1 WHERE id=?',(_digest(ident),)).rowcount:
                raise ValueError('unknown incident')

    def deliver(self, notify):
        """Single external consumer. Adapter must deduplicate by event id and confirm delivery."""
        for event in self.outbox():
            try:
                confirmed = notify(dict(event))
            except Exception:
                continue
            if confirmed is True:
                self.acknowledge(event['id'])

def main():
    p=argparse.ArgumentParser(description='Show redacted events. Printing never marks them delivered.')
    p.add_argument('journal',type=Path)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument('--watch', action='store_true')
    mode.add_argument('--ack',metavar='DELIVERED_EVENT_ID')
    args=p.parse_args()
    log=Journal(args.journal)
    try:
        if args.ack:
            log.acknowledge(args.ack)
            return
        seen=set()
        while True:
            for event in log.outbox():
                if event['id'] not in seen:
                    print(json.dumps(event),flush=True)
                    seen.add(event['id'])
            if not args.watch:
                return
            time.sleep(1)
    finally:
        log.close()

if __name__=='__main__':
    main()
