"""Tests for reading Claude's JSON result. Run: python3 -m unittest discover -s responder/tests"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import unittest

for k, v in (("RESPONDER_BIND", "127.0.0.1"), ("RESPONDER_TOKEN", "test"),
             ("RESPONDER_HA_URL", "https://example.invalid/")):
    os.environ.setdefault(k, v)
SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "root/usr/local/bin/responder"
loader = importlib.machinery.SourceFileLoader("responder", str(SCRIPT))
spec = importlib.util.spec_from_loader("responder", loader)
responder = importlib.util.module_from_spec(spec)
loader.exec_module(responder)

DENIAL = {"tool_name": "Bash", "tool_use_id": "toolu_x",
          "tool_input": {"command": "ls   /tmp\n| head", "description": "List /tmp"}}


def out(**d):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, **d})


class Result(unittest.TestCase):
    def test_report_without_refusals(self):
        got = responder.parse_result(0, out(result=" text\nVERDICT: unsure\n",
                                            permission_denials=[]), "")
        self.assertEqual(got, ("text\nVERDICT: unsure", [], 0.0))

    def test_cost_is_returned(self):
        got = responder.parse_result(0, out(result="r", total_cost_usd=0.0421), "")
        self.assertEqual(got.cost, 0.0421)

    def test_refusals_are_named(self):
        denied = responder.parse_result(0, out(result="r", permission_denials=[DENIAL]), "").denied
        self.assertEqual(denied, ["Bash: ls /tmp | head"])

    def test_read_refusal_names_the_file(self):
        d = {"tool_name": "Read", "tool_input": {"file_path": "/etc/responder/responder.env"}}
        denied = responder.parse_result(0, out(result="r", permission_denials=[d]), "").denied
        self.assertEqual(denied, ["Read: /etc/responder/responder.env"])

    def test_failed_run_raises_with_its_refusals(self):
        """As Claude Code prints it when a run hits its budget: no `result` key."""
        bad = json.dumps({"type": "result", "subtype": "error_max_budget_usd",
                          "is_error": True, "permission_denials": [DENIAL]})
        with self.assertRaisesRegex(RuntimeError, r"error_max_budget_usd.*refused Bash: ls"):
            responder.parse_result(1, bad, "")

    def test_failure_text_is_not_dropped(self):
        """7-15 December 2026: is_error with subtype success, the cause only in `result`."""
        bad = json.dumps({"type": "result", "subtype": "success", "is_error": True,
                          "result": "Credit balance is too low\nto run this", "api_error_status": 400,
                          "total_cost_usd": 0.12})
        with self.assertRaises(responder.ClaudeError) as cm:
            responder.parse_result(1, bad, "")
        msg = str(cm.exception)
        self.assertIn("claude failed (success): result: Credit balance is too low to run this", msg)
        self.assertIn("api_error_status: 400", msg)
        self.assertNotIn("\n", msg)
        self.assertEqual(cm.exception.cost, 0.12)

    def test_failure_text_is_capped(self):
        bad = json.dumps({"subtype": "success", "is_error": True, "result": "x" * 2000})
        with self.assertRaises(RuntimeError) as cm:
            responder.parse_result(1, bad, "")
        self.assertLessEqual(len(str(cm.exception)), len("claude failed (success): ") + 300)

    def test_output_that_is_not_json(self):
        with self.assertRaisesRegex(RuntimeError, "exited 1: not logged in"):
            responder.parse_result(1, "", "not logged in\n")


class Metrics(unittest.TestCase):
    def setUp(self):
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.prom = os.path.join(d.name, "responder.prom")
        for name, value in (("STATE_METRICS", os.path.join(d.name, "m.json")), ("PROM", self.prom)):
            old = getattr(responder, name)
            setattr(responder, name, value)
            self.addCleanup(setattr, responder, name, old)

    def text(self):
        return pathlib.Path(self.prom).read_text()

    def test_failures_count_up_and_a_success_resets(self):
        responder.record("failed", 0.1)
        responder.record("failed", 0.0)
        self.assertIn("responder_consecutive_failures 2\n", self.text())
        responder.record("no-action", 0.25)
        t = self.text()
        self.assertIn("responder_consecutive_failures 0\n", t)
        self.assertIn('responder_runs_total{verdict="failed"} 2\n', t)
        self.assertIn('responder_runs_total{verdict="no-action"} 1\n', t)
        self.assertIn("responder_cost_usd_total 0.3500\n", t)
        self.assertNotIn("responder_last_success_timestamp_seconds 0\n", t)

    def test_counts_survive_a_restart(self):
        responder.record("unsure", 0.2)
        responder.record(None, 0)   # what startup does
        self.assertIn('responder_runs_total{verdict="unsure"} 1\n', self.text())


if __name__ == "__main__":
    unittest.main()
