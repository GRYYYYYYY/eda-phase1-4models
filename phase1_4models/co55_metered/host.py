"""Integration hooks for a privately verified CO55 B broker. No I/O to any model."""
from hashlib import sha256
from pathlib import Path
import json

if __package__:
    from .journal import POLICY, SLOT
    from . import review
else:
    from journal import POLICY, SLOT
    import review_budget as review

MODEL = 'anthropic/claude-opus-5.5'

def validate_scope(scope):
    """A consistency check only, never a replacement for checking the owner's actual grant."""
    if not (scope.get('route') == 'CO55' and scope.get('slots') == [SLOT]
            and scope.get('official') is False and scope.get('policy') == POLICY
            and scope.get('paid_retries') is False and type(scope.get('concurrency')) is int
            and scope['concurrency'] == 1 and type(scope.get('reserve_micro')) is int
            and scope['reserve_micro'] == 0
            and all(k in scope and scope[k] is None for k in ('single_cny','slot_cny','pair_cny'))):
        raise ValueError('scope mismatch')

class Boundary:
    """One per new B segment. Bind to a fixed, verified parent, never to the last local retry."""
    def __init__(self, log, scope):
        validate_scope(scope)
        self.log = log
        self.base = scope['previous_posts']
        self.tools = scope['previous_tools']
        h = log.head()
        if (type(self.base) is not int or type(self.tools) is not int
                or self.base < 0 or self.tools < 0
                or self.base > h['posts'] or self.tools > h['tools']):
            raise ValueError('history not reconciled')

    def number(self, local):
        if type(local) is not int or local < 1:
            raise ValueError('bad request sequence')
        return self.base + local

    def before_post(self, row, data):
        """Call after account.prepare and all admission checks, before committing the POST."""
        seq = self.number(row['seq'])
        if (row.get('policy') != POLICY or sha256(data).hexdigest() != row.get('body_sha256')
                or row.get('client_sha256') != row['body_sha256']
                or row.get('input_bytes') != len(data) or len(data) > 3_000_000
                or row.get('client_bytes') != len(data)
                or not 0 < row['max_output'] == row['requested_output'] <= 32_768):
            raise ValueError('unexpected request')
        decision=self.log.begin(seq,row['body_sha256'])
        if decision != 'SEND_ONCE':
            if decision == 'RECONCILE':
                self.reconcile_required()
            else:
                self.log.incident('PROVIDER_ERROR','blocked:'+str(seq))
            raise ValueError(decision)
        return decision

    def reconcile_required(self):
        """Call on a failed transport or on recovery after acquiring the process lock."""
        p = self.log.pending()
        if p is not None:
            self.log.incident('REQUEST_UNCERTAIN','post:'+str(p[0]))
        return p is not None

    def after_verified_response(self, response_file):
        """Only after the existing stream, tool-link and model checks, settlement and fsync."""
        try:
            p=Path(response_file)
            if p.is_symlink() or not p.is_file():
                raise ValueError('missing response')
            raw=p.read_bytes()
            row=json.loads(raw)
            seq=self.number(row['seq'])
            if (row.get('status')!=200 or row.get('stream_complete') is not True
                    or row.get('stream_error') or row.get('observed') != MODEL
                    or row.get('body_sha256') != row.get('client_sha256')):
                raise ValueError('incomplete response')
            review.charges(row)
            state=self.log.settle(seq,row['body_sha256'],sha256(raw).hexdigest())
        except Exception:
            self.reconcile_required()
            raise
        if row.get('meter_warning'):
            self.log.incident('METER_WARNING','post:'+str(seq))
        return state

    def after_boundary(self, local_tool, verified_point, exit_code):
        if type(local_tool) is not int or local_tool < 1:
            raise ValueError('invalid tool counter')
        return self.log.after_tool(self.tools+local_tool,verified_point,exit_code)
