"""Loopback only. Simulate truncation after one successful native tool round trip."""
import base64
import os
from budget_v2 import Account, MAX_OUT
from checks import channel, legacy, request, save
from gate_control import completed


class Fixture:
    def __init__(self, folder):
        assert not os.getenv("SSY_AUTH_FILE")
        self.account = Account()
        self.folder = folder

    def prepare(self, req, data, prior, slot):
        _, row = request(req, prior, slot, data)
        assert row["max_output"] == MAX_OUT
        assert self.account.prepare(data, row, prior) == data
        self.row = row

    def complete(self, raw, response, prior):
        row = self.row
        assert response.status == 200
        if prior:
            assert len(prior) == 1 and row["returns_success"]
            assert raw.count(b'"end_turn"') == 1
            raw = raw.replace(b'"end_turn"', b'"max_tokens"')
            raw = raw.replace(b'"output_tokens": 4', b'"output_tokens": 32768')
        row.update(status=response.status)
        legacy.summarize(raw, response.headers, row)
        if prior:
            assert row["usage"]["output_tokens"] == MAX_OUT
        for k in ("cache_creation_input_tokens", "cache_read_input_tokens"):
            row["usage"].setdefault(k, 0)
        row.update(self.account.settle(row["usage"], row["input_bytes"], row["max_output"]))
        prior.append(row)
        save(self.folder / f"result-{len(prior)}.json", row)
        reply = dict(status=200, type=response.getheader("Content-Type"),
                     payload=base64.b64encode(raw).decode())
        return completed(reply, row, channel.MODEL, self.account.inflight)

    def close(self):
        save(self.folder / "fixture-ledger.json", self.account.close())
