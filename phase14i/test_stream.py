"""Synthetic regression tests. All inputs are created in memory."""

import hashlib
import json
import unittest

from phase14i.stream import MODEL, summarize


def fixture():
    usage = dict(
        input_tokens=7,
        output_tokens=1,
        cache_read_input_tokens=11,
        cache_creation_input_tokens=3,
        cache_creation={"ephemeral_5m_input_tokens": 3},
    )
    msg = dict(role="assistant", model=MODEL, id="synthetic", content=[], usage=usage)
    return [
        dict(type="message_start", message=msg),
        dict(
            type="content_block_start",
            index=0,
            content_block=dict(type="thinking", thinking="", signature=""),
        ),
        dict(
            type="content_block_delta",
            index=0,
            delta=dict(type="thinking_delta", thinking="", estimated_tokens=None),
        ),
        dict(
            type="content_block_delta",
            index=0,
            delta=dict(type="signature_delta", signature="synthetic-signature"),
        ),
        dict(type="content_block_stop", index=0),
        dict(
            type="content_block_start",
            index=1,
            content_block=dict(
                type="tool_use", id="example", name="mcp__eda__run", input={}
            ),
        ),
        dict(
            type="content_block_delta",
            index=1,
            delta=dict(type="input_json_delta", partial_json='{"command":"fixture"}'),
        ),
        dict(type="content_block_stop", index=1),
        dict(
            type="message_delta",
            delta=dict(stop_reason="tool_use"),
            usage=dict(
                output_tokens=12,
                cache_creation={"ephemeral_1h_input_tokens": 3},
                output_tokens_details={"thinking_tokens": 1, "extra": 0},
            ),
        ),
        dict(type="message_stop"),
    ]


def wire(frames):
    return b"".join(
        b"data: " + json.dumps(event).encode() + b"\n\n" for event in frames
    )


class ResponseTests(unittest.TestCase):
    def test_annotation_changes_only_wire_digest(self):
        frames = fixture()
        del frames[2]["delta"]["estimated_tokens"]
        baseline = summarize(wire(frames))
        for annotation in (None, 0, 17):
            with self.subTest(annotation=annotation):
                frames[2]["delta"]["estimated_tokens"] = annotation
                data = wire(frames)
                result = summarize(data)
                self.assertEqual(
                    result["response_sha256"], hashlib.sha256(data).hexdigest()
                )
                self.assertNotEqual(
                    result["response_sha256"], baseline["response_sha256"]
                )
                self.assertEqual(
                    result, dict(baseline, response_sha256=result["response_sha256"])
                )

    def test_signature_binds_history(self):
        frames = fixture()
        before = summarize(wire(frames))
        frames[3]["delta"]["signature"] += "-changed"
        self.assertNotEqual(
            before["assistant_sha256"], summarize(wire(frames))["assistant_sha256"]
        )

    def test_ambiguous_or_nested(self):
        for extra in (
            {"partial_json": None},
            {"text": "other"},
            {"model": 1},
            {"meta": []},
            {"meta": {}},
        ):
            with self.subTest(extra=extra):
                frames = fixture()
                frames[2]["delta"].update(extra)
                with self.assertRaisesRegex(ValueError, "block_delta"):
                    summarize(wire(frames))

    def test_cumulative_usage_only(self):
        frames = fixture()
        result = summarize(wire(frames))
        self.assertEqual(
            result["usage"],
            dict(
                input_tokens=7,
                cache_creation_input_tokens=3,
                cache_read_input_tokens=11,
                output_tokens=12,
            ),
        )
        frames[8]["usage"]["input_tokens"] = 8
        with self.assertRaisesRegex(ValueError, "usage_changed"):
            summarize(wire(frames))

    def test_missing_usage_and_truncated_stream(self):
        frames = fixture()
        with self.assertRaises(ValueError):
            summarize(wire(frames[:-1]))
        del frames[8]["usage"]["output_tokens"]
        with self.assertRaisesRegex(ValueError, "incomplete_stream"):
            summarize(wire(frames))

    def test_wrong_model_or_tool(self):
        frames = fixture()
        frames[0]["message"]["model"] = "unexpected"
        with self.assertRaisesRegex(ValueError, "response_model"):
            summarize(wire(frames))
        frames = fixture()
        frames[5]["content_block"]["name"] = "unexpected"
        with self.assertRaisesRegex(ValueError, "external_tool"):
            summarize(wire(frames))

    def test_duplicate_keys_and_duplicate_stop(self):
        frames = fixture()
        frames[6]["delta"]["partial_json"] = '{"command":"a","command":"b"}'
        with self.assertRaises(ValueError):
            summarize(wire(frames))
        frames = fixture()
        with self.assertRaises(ValueError):
            summarize(wire(frames + [frames[-1]]))
