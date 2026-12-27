"""In-memory component tests. No CLI, EDA tools, Docker or external network."""

import io
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from . import transport as tx
from .pulse import Drain

COMMENT = b": waiting for validated response\n\n"
BODY = b"event: message_stop\ndata: {}\n\n"


def headers(size):
    result = Message()
    result["Content-Length"] = str(size)
    return result


class Framing(unittest.TestCase):
    def test_payload_preserved(self):
        for n in (2_999_217, 2_999_999, 3_000_000, 3_000_001, 4_194_303, 4_194_304):
            with self.subTest(size=n):
                wire = b"{}" + b" " * (n - 2)
                self.assertEqual(tx.read_body(headers(n), io.BytesIO(wire)), wire)

    def test_reject_before_read(self):
        duplicate = headers(2)
        duplicate["Content-Length"] = "2"
        mixed = headers(2)
        mixed["Transfer-Encoding"] = "chunked"
        for h in (Message(), headers(0), headers(-1), headers(4_194_305), duplicate, mixed):
            source = Mock()
            with self.assertRaises(ValueError):
                tx.read_body(h, source)
            source.read.assert_not_called()

    def test_truncated(self):
        with self.assertRaisesRegex(ValueError, "truncated_request"):
            tx.read_body(headers(3), io.BytesIO(b"{}"))


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.handler = Mock()
        self.handler.wfile = io.BytesIO()
        self.drain = Drain(self.handler, self.out, 1)

    def start_comments(self):
        # Release the real worker immediately and wait on its first flush.
        flushed = Event()
        self.handler.wfile.flush = flushed.set
        with patch.object(tx, "FIRST", 0), self.drain:
            self.assertTrue(flushed.wait(5))
        self.assertEqual(self.handler.wfile.getvalue(), COMMENT)

    def test_quick(self):
        with self.drain:
            pass
        self.drain.deliver(BODY)
        self.assertEqual(self.handler.wfile.getvalue(), BODY)
        self.handler.connection.settimeout.assert_called_once_with(15.0)

    def test_wait_then_deliver(self):
        self.start_comments()
        self.drain.deliver(BODY)
        self.assertEqual(self.handler.wfile.getvalue(), COMMENT + BODY)
        self.handler.send_response.assert_called_once_with(200)

    def test_invalid_after_header(self):
        self.start_comments()
        self.drain.fail()
        wire = self.handler.wfile.getvalue()
        self.assertTrue(wire.startswith(COMMENT + b"event: error\n"))
        self.assertNotIn(BODY, wire)

    def test_closed_during_wait(self):
        self.start_comments()
        (self.out / "client-ended.json").touch()
        with self.assertRaises(BrokenPipeError):
            self.drain.deliver(BODY)
        self.assertEqual(self.handler.wfile.getvalue(), COMMENT)

    def test_deadline(self):
        self.drain.deadline = 0
        with self.assertRaises(BrokenPipeError):
            self.drain.deliver(BODY)
        self.handler.send_response.assert_not_called()

    def test_peer_disconnect(self):
        self.handler.wfile = Mock()
        self.handler.wfile.write.side_effect = BrokenPipeError
        with patch.object(tx, "FIRST", 0), self.drain:
            self.drain.thread.join(5)
        self.assertTrue(self.drain.lost)
        with self.assertRaises(BrokenPipeError):
            self.drain.deliver(BODY)
        self.handler.wfile.write.assert_called_once_with(COMMENT)


if __name__ == "__main__":
    unittest.main()
