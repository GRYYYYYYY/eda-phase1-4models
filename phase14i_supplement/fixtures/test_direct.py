"""Offline regressions for one pinned binary. Success reproduces DIRECT blockers."""
import json
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mock_cli


class Direct(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        mock_cli.loopback()
        print(json.dumps(mock_cli.verify(mock_cli.BINARY)), flush=True)

    def run_case(self, case, count, success, rc):
        r = mock_cli.exercise(case)
        print(json.dumps(r), flush=True)
        self.assertFalse(r["errors"] or r["expired"] or r["token_echo"])
        self.assertEqual(r["rc"], rc)
        self.assertEqual(r["success"], success)
        self.assertEqual(r["result_seen"], case != "writeback")
        self.assertEqual(len(r["posts"]), count)
        self.assertEqual(r["inference_posts"], count)
        self.assertEqual(r["rpc"][0], dict(token_present=True, client_match=True, upstream_match=True))
        for p in r["posts"]:
            self.assertFalse(p["before_prompt"])
            self.assertTrue(all(p[key] for key in ("model_ok", "auth_ok", "effort_ok",
                                                   "limit_ok", "tools_ok")))
        return r

    def test_single_and_tools(self):
        for case, codes, results in [
            ("ok", [], [0]), ("tool", [0], [0, 1]),
            ("multi", [0, 0, 0, 7], [0, 1, 2, 1]),
            ("background", [0], [0, 1]),
        ]:
            with self.subTest(case=case):
                r = self.run_case(case, len(results), True, 0)
                self.assertEqual([x["rc"] for x in r["rpc"][1:]], codes)
                posts = r["posts"]
                self.assertEqual([x["tool_results"] for x in posts], results)
                self.assertTrue(all(x["status"] == 200 and x["stream"] for x in posts))
                self.assertTrue(all(x["matched_results"] for x in posts[1:]))
                if case == "background":
                    self.assertGreaterEqual(posts[0]["ms"], 1900)
                    self.assertGreaterEqual(posts[1]["ms"] - posts[0]["ms"], 1900)

    def test_400_reissue(self):
        posts = self.run_case("400", 4, False, 1)["posts"]
        self.assertTrue(all(p["stream"] and p["status"] == 400 for p in posts))
        self.assertEqual([p["same_messages"] for p in posts[1:]], [True, True, False])
        self.assertFalse(posts[-1]["same_body"])

    def test_404_nonstream_fallback(self):
        for case, status, success in [("404", 404, False), ("404_once", 200, True)]:
            with self.subTest(case=case):
                posts = self.run_case(case, 2, success, int(not success))["posts"]
                self.assertEqual([p["stream"] for p in posts], [True, False])
                self.assertEqual([p["status"] for p in posts], [404, status])
                self.assertTrue(posts[1]["same_messages"])
                self.assertFalse(posts[1]["same_body"])

    def test_other_http(self):
        for case in ("429", "500", "503"):
            with self.subTest(case=case):
                p = self.run_case(case, 1, False, 1)["posts"][0]
                self.assertEqual(p["status"], int(case))
                self.assertTrue(p["stream"])

    def test_no_first_byte(self):
        p = self.run_case("first_byte", 1, False, 1)["posts"][0]
        self.assertTrue(p["stream"] and p["no_headers"] and p["client_closed"])
        self.assertIsNone(p["status"])
        self.assertLess(p["wait_ms"], 5000)

    def test_partial_http_200(self):
        p = self.run_case("broken_stream", 1, False, 1)["posts"][0]
        self.assertTrue(p["stream"] and p["partial"])
        self.assertEqual(p["status"], 200)
        self.assertFalse(p["body_sent"])

    def test_stdout_cut(self):
        r = self.run_case("writeback", 1, False, 0)
        self.assertEqual(r["cut"], dict(answer_parsed=True, pipe_closed=True))
        self.assertTrue(r["posts"][0]["body_sent"])

    def test_compaction(self):
        for case, extra in (("three_tools", 0), ("compact_summary", 1), ("compact", 2)):
            with self.subTest(case=case):
                r = self.run_case(case, 4 + extra, True, 0)
                self.assertEqual(r["compact_boundary"], int(extra > 0))
                self.assertEqual(len(r["rpc"][1:]), 3)
                posts = r["posts"]
                self.assertTrue(all(p["stream"] and p["status"] == 200 for p in posts))
                self.assertEqual(sum(p["summary_marker"] for p in posts), extra)
                regular = [p for p in posts if not p["summary_marker"]]
                self.assertEqual([p["results_from"] for p in regular], [[], [1], [2], [3]])
                self.assertTrue(all(p["matched_results"] for p in regular[1:]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
