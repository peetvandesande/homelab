"""Tests for `lab`, the responder's only shell command. Run: python3 -m unittest discover -s responder/tests"""
import importlib.machinery
import importlib.util
import os
import pathlib
import tempfile
import unittest
from unittest import mock

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "root/usr/local/bin/lab"
loader = importlib.machinery.SourceFileLoader("lab", str(SCRIPT))
spec = importlib.util.spec_from_loader("lab", loader)
lab = importlib.util.module_from_spec(spec)
loader.exec_module(lab)


class Hosts(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "hosts")
        with open(path, "w") as f:
            f.write("# fleet\nprometheus\nloki\n")
        p = mock.patch.object(lab, "HOSTS_FILE", path)
        p.start()
        self.addCleanup(p.stop)


class Ssh(Hosts):
    def test_builds_argv_without_a_shell(self):
        argv = lab.ssh_argv(["prometheus", "systemctl", "status", "x"])
        self.assertEqual(argv[-4:], ["responder@prometheus.home", "systemctl", "status", "x"])
        self.assertEqual(argv[argv.index("--") + 1], "responder@prometheus.home")

    def test_shell_metacharacters_only_reach_the_remote_side(self):
        argv = lab.ssh_argv(["loki", "journalctl -u x | grep y; $(id) `id` > /tmp/z"])
        self.assertEqual(argv[-1], "journalctl -u x | grep y; $(id) `id` > /tmp/z")
        self.assertEqual(argv[0], "ssh")

    def test_option_like_hosts_are_refused(self):
        for bad in ["-oProxyCommand=id", "-F", "--", "-J", "-o", "user@prometheus",
                    "prometheus.home", "192.168.8.52", "Prometheus", "a/b", "a b", "prometheus;id", ""]:
            with self.assertRaises(lab.Refused, msg=bad):
                lab.ssh_argv([bad, "uptime"])

    def test_unknown_host_is_refused(self):
        with self.assertRaisesRegex(lab.Refused, "not a fleet host"):
            lab.ssh_argv(["ruby", "uptime"])

    def test_lexie_is_refused_even_if_listed(self):
        with open(lab.HOSTS_FILE, "a") as f:
            f.write("lexie\n")
        with self.assertRaisesRegex(lab.Refused, "Loki"):
            lab.ssh_argv(["lexie", "uptime"])

    def test_needs_a_command(self):
        with self.assertRaises(lab.Refused):
            lab.ssh_argv(["prometheus"])

    def test_missing_hosts_file_refuses_everything(self):
        with mock.patch.object(lab, "HOSTS_FILE", "/nonexistent"):
            with self.assertRaises(lab.Refused):
                lab.ssh_argv(["prometheus", "uptime"])


class Dig(unittest.TestCase):
    def test_plain_lookup(self):
        self.assertEqual(lab.dig_argv(["themis.home"])[-2:], ["themis.home", "A"])
        self.assertEqual(lab.dig_argv(["x.example", "aaaa"])[-1], "AAAA")

    def test_reverse_lookup_of_an_address(self):
        self.assertEqual(lab.dig_argv(["192.168.8.50", "PTR"])[-2], "50.8.168.192.in-addr.arpa")

    def test_options_servers_and_files_are_refused(self):
        for bad in ["-f", "-fhosts", "@8.8.8.8", "+short", "-x", "a b", "a;b", "$(id)", "a/b", "", "-"]:
            with self.assertRaises(lab.Refused, msg=bad):
                lab.dig_argv([bad])

    def test_type_is_a_fixed_set(self):
        for bad in ["AXFR", "-t", "@x", "ANY", "A;id"]:
            with self.assertRaises(lab.Refused, msg=bad):
                lab.dig_argv(["x.home", bad])


class Queries(unittest.TestCase):
    def test_unknown_options_are_refused(self):
        for fn, args in [(lab.prom, ["up", "--url", "file:///etc/passwd"]),
                         (lab.prom, ["up", "--range"]),
                         (lab.loki, ["{a=\"b\"}", "--endpoint", "x"]),
                         (lab.loki, ["{a=\"b\"}", "--limit", "99999"]),
                         (lab.loki, ["{a=\"b\"}", "--limit", "x"]),
                         (lab.loki, ["{a=\"b\"}", "--since", "-1h"]),
                         (lab.prom, ["up", "--range", "9999d"]),
                         (lab.prom, ["up", "extra"])]:
            with self.assertRaises(lab.Refused, msg=str(args)):
                fn(args)

    def test_only_the_fixed_servers_are_asked(self):
        seen = []

        def fake(url, params):
            seen.append(url)
            return {"status": "success", "data": {"result": [
                {"metric": {"__name__": "up", "job": "node"}, "value": [1, "1"]}]}}
        with mock.patch.object(lab, "get_json", fake):
            out = lab.prom(["up{job=\"file:///etc/passwd\"}"])
        self.assertEqual(seen, [f"{lab.PROM_URL}/api/v1/query"])
        self.assertEqual(out, 'up{job="node"}  1')

    def test_loki_lines_are_compact_and_ordered(self):
        d = {"status": "success", "data": {"result": [{"stream": {"host": "a"}, "values": [
            ["2000000000000000000", "late\n  line"], ["1000000000000000000", "early"]]}]}}
        with mock.patch.object(lab, "get_json", lambda *a: d):
            out = lab.loki(["{host=\"a\"}"]).splitlines()
        self.assertTrue(out[0].endswith("a early"))
        self.assertTrue(out[1].endswith("a late line"))

    def test_output_is_capped(self):
        self.assertLess(len(lab.cap("x" * 100000)), lab.MAX_OUTPUT + 200)


class Environment(unittest.TestCase):
    ENV = {"ANTHROPIC_API_KEY": "k", "RESPONDER_TOKEN": "t", "RESPONDER_HA_URL": "u",
           "PATH": "/usr/bin", "HOME": "/h"}

    def test_clean_env_drops_the_key_and_settings(self):
        self.assertEqual(lab.clean_env(self.ENV), {"PATH": "/usr/bin", "HOME": "/h"})

    def test_children_never_see_them(self):
        with mock.patch.dict(os.environ, self.ENV, clear=True):
            got = lab.run(["/usr/bin/env"])
        self.assertIn("PATH=/usr/bin", got)
        for secret in ("ANTHROPIC_API_KEY", "RESPONDER_"):
            self.assertNotIn(secret, got)

    def test_main_scrubs_its_own_environment(self):
        with mock.patch.dict(os.environ, self.ENV, clear=True):
            with self.assertRaises(lab.Refused):
                lab.main(["nonsense"])
            self.assertEqual(sorted(os.environ), ["HOME", "PATH"])

    def test_unknown_subcommand(self):
        with self.assertRaises(lab.Refused):
            lab.main(["curl", "https://example.invalid"])


if __name__ == "__main__":
    unittest.main()
