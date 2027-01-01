"""Tests for `lab`, the responder's only shell command. Run: python3 -m unittest discover -s responder/tests"""
import importlib.machinery
import importlib.util
import os
import pathlib
import subprocess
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


class Repository(unittest.TestCase):
    """The repository as lab reads it: main as published, with two commits, and one request's working copy."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        top = os.path.realpath(d.name)
        self.repo, self.scratch, self.outside = f"{top}/repo", f"{top}/implement", f"{top}/secret"
        os.makedirs(f"{self.repo}/grafana/dashboards")
        os.makedirs(f"{self.repo}/runbooks")
        with open(self.outside, "w") as f:
            f.write("ANTHROPIC_API_KEY=beautiful\n")
        self.put("CLAUDE.md", "# Homelab\nEvery enrolled host.\n")
        self.put("grafana/dashboards/fleet.json", '{"description": "Every enrolled host."}\n')
        self.put("runbooks/rules.toml", "[[rule]]\nname = \"restart-core-unit\"\n")
        self.git("init", "-q", "-b", "main")
        self.commit("grafana: a fleet dashboard")
        self.put("grafana/dashboards/fleet.json", '{"description": "Every enrolled host. It\'s a beautiful day."}\n')
        self.commit("Workflow verification #foo (ticket 31)")
        self.second = self.git("rev-parse", "HEAD").strip()
        os.symlink(self.outside, f"{self.repo}/grafana/link")
        os.makedirs(f"{self.scratch}/32/grafana/dashboards")
        with open(f"{self.scratch}/32/grafana/dashboards/new.json", "w") as f:
            f.write('{"title": "Only in the working copy"}\n')
        for name, value in (("REPO", self.repo), ("SCRATCH", self.scratch)):
            p = mock.patch.object(lab, name, value)
            p.start()
            self.addCleanup(p.stop)

    def put(self, path, text):
        with open(f"{self.repo}/{path}", "w") as f:
            f.write(text)

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                              check=True, capture_output=True, text=True).stdout

    def commit(self, subject):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", subject)

    def refused(self, call, *args):
        with self.assertRaises(lab.Refused):
            call(*args)


class Search(Repository):
    def test_grep_finds_text_whatever_its_case_and_says_where(self):
        self.assertEqual(lab.grep(["BEAUTIFUL day"], self.repo).split(":")[:2], ["./grafana/dashboards/fleet.json", "1"])
        self.assertEqual(lab.grep(["enrolled", "CLAUDE.md"], self.repo), "CLAUDE.md:2:Every enrolled host.")
        self.assertEqual(lab.grep(["restart-(core|failed)-unit", "runbooks"], self.repo), 'runbooks/rules.toml:2:name = "restart-core-unit"')
        self.assertEqual(lab.grep(["no such text anywhere"], self.repo), "no matches")

    def test_grep_reads_nothing_outside_the_repository(self):
        self.assertNotIn("ANTHROPIC", lab.grep(["beautiful"], self.repo))        # the link is in the tree, and is not followed
        for path in ("..", "../secret", self.outside, "/etc", "grafana/link", "grafana/../../secret", ".git", ".git/config"):
            self.refused(lab.grep, ["beautiful", path], self.repo)
        self.assertNotIn("ticket 31", lab.grep(["ticket 31"], self.repo))        # git's own files are no part of it

    def test_grep_takes_a_pattern_and_a_path_and_no_option(self):
        for args in ([], [""], ["a", "b", "c"], ["a", "-f"], ["a", "--include=*"], ["x", "-r"]):
            self.refused(lab.grep, args, self.repo)
        self.assertEqual(lab.grep(["-f"], self.repo), "no matches")               # a pattern that looks like an option is a pattern
        self.refused(lab.grep, ["("], self.repo)                                   # grep's own word for a pattern it cannot read

    def test_long_lines_and_long_lists_are_cut(self):
        self.put("grafana/dashboards/big.json", "needle " + "x" * 5000 + "\n" + "needle\n" * 500)
        got = lab.grep(["needle", "grafana/dashboards/big.json"], self.repo).splitlines()
        self.assertEqual(len(got), lab.MAX_LINES + 1)
        self.assertLessEqual(max(map(len, got)), lab.MAX_LINE)
        self.assertIn("301 more matching lines not shown", got[-1])

    def test_find_matches_names_and_paths(self):
        self.assertEqual(lab.find(["*.toml"], self.repo), "runbooks/rules.toml")
        self.assertEqual(lab.find(["grafana/*/fleet*"], self.repo), "grafana/dashboards/fleet.json")
        self.assertEqual(lab.find(["dashboards/*.json"], self.repo), "grafana/dashboards/fleet.json")
        self.assertEqual(lab.find(["*.json", "runbooks"], self.repo), "no files match")
        self.assertNotIn(".git/", lab.find(["*"], self.repo))
        for args in ([], ["-name"], ["*", ".."], ["*", "/etc"]):
            self.refused(lab.find, args, self.repo)

    def test_ls_lists_a_directory_of_the_repository(self):
        self.assertEqual(lab.ls([], self.repo), "CLAUDE.md\ngrafana/\nrunbooks/")
        self.assertEqual(lab.ls(["grafana/dashboards"], self.repo), "fleet.json")
        self.assertEqual(lab.ls(["CLAUDE.md"], self.repo), "CLAUDE.md")
        self.assertIn("no such file", lab.ls(["nowhere"], self.repo))
        for args in (["a", "b"], [".."], ["-la"], ["/"], [".git"]):
            self.refused(lab.ls, args, self.repo)

    def test_a_request_searches_its_own_working_copy(self):
        self.assertEqual(lab.repo_root(f"{self.scratch}/32"), f"{self.scratch}/32")
        self.assertEqual(lab.repo_root(f"{self.scratch}/32/grafana/dashboards"), f"{self.scratch}/32")
        for elsewhere in (self.scratch, self.repo, "/", "/proc/self", f"{self.scratch}/../secret"):
            self.assertEqual(lab.repo_root(elsewhere), self.repo, elsewhere)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(f"{self.scratch}/32/grafana")
        self.assertIn("grafana/dashboards/new.json", lab.main(["grep", "only in the working copy"]))
        self.assertEqual(lab.main(["find", "*.json"]), "grafana/dashboards/new.json")
        self.assertEqual(lab.main(["grep", "working copy", f"{self.scratch}/32/grafana"]).split(":")[0], "grafana/dashboards/new.json")
        self.refused(lab.main, ["grep", "beautiful", self.repo])                  # main is not part of a working copy
        os.chdir(here)
        self.assertEqual(lab.main(["grep", "only in the working copy"]), "no matches")


class History(Repository):
    def run_git(self, *args):
        return lab.run(lab.git_argv(list(args)), env=lab.git_env())

    def test_log_lists_mains_commits_and_finds_one_by_its_message(self):
        log = self.run_git("log").splitlines()
        self.assertEqual([line.split(" ", 2)[2] for line in log], ["Workflow verification #foo (ticket 31)", "grafana: a fleet dashboard"])
        self.assertTrue(self.second.startswith(log[0].split()[0]))
        self.assertEqual(len(self.run_git("log", "--grep", "TICKET 31").splitlines()), 1)
        self.assertEqual(len(self.run_git("log", "--limit", "1").splitlines()), 1)
        self.assertEqual(len(self.run_git("log", "runbooks").splitlines()), 1)
        self.assertEqual(self.run_git("log", "--grep", "--all"), "")              # text to look for, never an option

    def test_show_gives_a_commits_message_and_diff(self):
        got = self.run_git("show", self.second[:10])
        self.assertIn("Workflow verification #foo (ticket 31)", got)
        self.assertIn("-{\"description\": \"Every enrolled host.\"}", got)
        self.assertIn("+{\"description\": \"Every enrolled host. It's a beautiful day.\"}", got)
        self.assertNotIn("diff --git", self.run_git("show", self.second, "runbooks"))

    def test_history_is_mains_from_inside_a_working_copy_too(self):
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(f"{self.scratch}/32")
        self.assertIn("ticket 31", lab.main(["git", "log", f"{self.scratch}/32/grafana"]))
        self.assertIn("beautiful day", lab.main(["git", "show", self.second]))

    def test_nothing_but_log_and_show_and_nothing_git_reads_as_an_option(self):
        for args in ([], ["push"], ["config", "core.pager", "x"], ["-c", "core.pager=x", "log"], ["log", "--output=/tmp/x"],
                     ["log", "-p"], ["log", "--limit", "0"], ["log", "--limit", "many"], ["log", "a", "b"], ["log", "../x"],
                     ["log", "/etc"], ["log", ".git"], ["show"], ["show", "HEAD"], ["show", "--ext-diff"], ["show", "main"],
                     ["show", self.second, "--textconv"], ["show", self.second, "-x"], ["show", self.second, "a", "b"],
                     ["show", "abc"], ["show", self.second + "^{/x}"], ["diff"], ["grep", "x"]):
            self.refused(lab.git_argv, args)
        argv = lab.git_argv(["show", self.second, "grafana"])
        self.assertEqual(argv[argv.index("--") - 1:], [self.second, "--", "grafana"])
        self.assertTrue({"--no-ext-diff", "--no-textconv", "--no-pager"} <= set(argv))

    def test_the_environment_cannot_point_git_elsewhere(self):
        env = lab.git_env({"GIT_DIR": "/x", "GIT_EXTERNAL_DIFF": "/x", "GIT_CONFIG_GLOBAL": "/x", "ANTHROPIC_API_KEY": "k",
                           "RESPONDER_TOKEN": "t", "PATH": "/usr/bin"})
        self.assertEqual(env, {"PATH": "/usr/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0"})


if __name__ == "__main__":
    unittest.main()
