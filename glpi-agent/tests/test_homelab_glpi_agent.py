"""Tests for homelab-glpi-agent's reading of the agent's log. Run: python3 -m unittest discover -s glpi-agent/tests"""
import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "root/usr/local/sbin/homelab-glpi-agent"

OK = "[info] target server0: server https://itsm.sogode.com/front/inventory.php\n" \
     "[info] New inventory from glpi-2026-12-07-10-00-00 for server0\n"


class Wrapper(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.d = pathlib.Path(self.dir.name)
        self.prom = self.d / "glpi_agent.prom"

    def run_with(self, output, rc=0):
        agent = self.d / "glpi-agent"
        (self.d / "out.txt").write_text(output)
        agent.write_text(f"#!/bin/sh\ncat '{self.d / 'out.txt'}' >&2\nexit {rc}\n")
        agent.chmod(0o755)
        env = dict(os.environ, GLPI_AGENT=str(agent), GLPI_AGENT_TEXTFILE=str(self.prom))
        result = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True)
        metrics = {}
        for line in self.prom.read_text().splitlines():
            if not line.startswith("#"):
                name, value = line.split()
                metrics[name] = int(value)
        return result, metrics

    def test_accepted(self):
        result, m = self.run_with(OK)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(m["glpi_agent_last_run_success"], 1)
        self.assertEqual(m["glpi_agent_last_success_timestamp_seconds"], m["glpi_agent_last_run_timestamp_seconds"])
        self.assertIn("New inventory", result.stderr)

    def test_error_line_fails_although_the_agent_exits_0(self):
        result, m = self.run_with(OK + "[error] [http client] communication error: 500 Can't connect\n")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(m["glpi_agent_last_run_success"], 0)

    def test_no_inventory_line_fails(self):
        result, m = self.run_with("[info] target server0: server https://itsm.sogode.com/\n")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(m["glpi_agent_last_run_success"], 0)

    def test_agent_exit_status_fails(self):
        result, _ = self.run_with(OK, rc=1)
        self.assertEqual(result.returncode, 1)

    def test_never_succeeded_reports_zero(self):
        _, m = self.run_with("[error] no server\n")
        self.assertEqual(m["glpi_agent_last_success_timestamp_seconds"], 0)

    def test_failure_keeps_the_last_success(self):
        self.prom.write_text("glpi_agent_last_success_timestamp_seconds 1700000000\n")
        _, m = self.run_with("[error] no server\n")
        self.assertEqual(m["glpi_agent_last_success_timestamp_seconds"], 1700000000)


if __name__ == "__main__":
    unittest.main()
