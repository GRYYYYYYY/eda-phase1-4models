"""In-memory policy tests. Never opens a network connection."""

from unittest.mock import patch
import json
import socket
import unittest
import contextlib
import io
from cpu_docker.vm import metadata_host as host
from cpu_docker.vm.audit_metadata import compare


class FixedPaths(unittest.TestCase):
    def simulate(self, wire):
        with contextlib.ExitStack() as stack:
            a, b = socket.socketpair()
            stack.enter_context(a)
            stack.enter_context(b)
            b.sendall(wire)
            b.shutdown(socket.SHUT_WR)
            log = io.StringIO()
            replies = {
                b"CATALOG": dict(
                    status=200, tls="TLSv1.3", digest="00" * 32, ids=list(host.TARGETS)
                ),
                b"NOAUTH": dict(status=401, tls="TLSv1.3"),
            }
            with (
                patch.object(
                    host, "request", side_effect=lambda op, ctx: replies[op]
                ) as req,
                contextlib.redirect_stdout(log),
            ):
                count = host.process(a, None)
                self.assertEqual(count, req.call_count)
            a.shutdown(socket.SHUT_WR)
            return [json.loads(x) for x in log.getvalue().splitlines()], count

    def test_fixed_ops_and_identity(self):
        log, n = self.simulate(b"POST\nOTHER_HOST\nCATALOG\nCATALOG\nNOAUTH\nEND\n")
        self.assertEqual(n, 2)
        guest = [
            dict(operation="CATALOG", channel="chatgpt", reply=dict(denied="channel"))
        ]
        for k, row in zip(
            ["POST", "OTHER_HOST", "CATALOG", "CATALOG", "NOAUTH"], log, strict=True
        ):
            guest.append(dict(operation=k, channel="ssy", reply=row["response"]))
        log.append(dict(metadata_attempts=n, inference_permitted=False))
        self.assertEqual(compare(log, guest)["model_calls"], 0)
        guest[-1]["reply"] = {"status": 200}
        self.assertRaises(AssertionError, compare, log, guest)

    def test_no_dynamic_requests(self):
        rows, n = self.simulate(
            b"GET https://elsewhere.invalid/\nCATALOG?x=1\nPOST /v1/messages\nNOAUTH extra\nEND\n"
        )
        self.assertEqual(n, 0)
        self.assertTrue(all(x["response"] == {"denied": "policy"} for x in rows))

    def test_reject_long_frames(self):
        a, b = socket.socketpair()
        with a, b, patch.object(host, "request") as req:
            b.sendall(b"X" * 64 + b"NOAUTH\nEND\n")
            self.assertEqual(host.process(a, None), 0)
            req.assert_not_called()

    def test_error_spends_permitted_attempt(self):
        a, b = socket.socketpair()
        with (
            a,
            b,
            patch.object(host, "request", side_effect=TimeoutError) as req,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            b.sendall(b"CATALOG\nCATALOG\nEND\n")
            self.assertEqual(host.process(a, None), 1)
            self.assertEqual(req.call_count, 1)
