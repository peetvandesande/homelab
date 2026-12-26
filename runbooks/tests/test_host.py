"""Tests for the host side: the forced command's parser and the restart program's filters.
Run: python3 -m unittest discover -s runbooks/tests"""
import importlib.machinery
import importlib.util
import os
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1] / "root" / "usr/local"


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


forced = load("forced", ROOT / "bin/homelab-runbook")
patched = load("patched", ROOT / "sbin/homelab-restart-patched")

ALLOWED = {"restart-unit a.service", "rerun-job b.service", "restart-services", "free-disk", "noop", "reboot", "booted"}


class Parser(unittest.TestCase):
    def test_a_reboot_and_the_question_that_proves_it(self):
        for verb in ("reboot", "booted"):
            self.assertEqual(forced.parse(verb, ALLOWED), (verb, ""))
            self.assertIsNone(forced.parse(verb, {"noop"}), verb)            # not on a host no reboot rule names
        for command in ("reboot now", "reboot -f", "reboot;id", "reboot\n", "REBOOT", "booted x", "reboot a.service"):
            self.assertIsNone(forced.parse(command, ALLOWED | {command}), repr(command))

    def test_the_five_forms(self):
        self.assertEqual(forced.parse("restart-unit a.service", ALLOWED), ("restart-unit", "a.service"))
        self.assertEqual(forced.parse("rerun-job b.service", ALLOWED), ("rerun-job", "b.service"))
        for verb in ("restart-services", "free-disk", "noop"):
            self.assertEqual(forced.parse(verb, ALLOWED), (verb, ""))

    def test_injection_is_refused(self):
        for command in (
            "restart-unit a.service; id", "restart-unit a.service && id", "restart-unit a.service | id",
            "restart-unit a.service\n", "restart-unit a.service\nid", "\nrestart-unit a.service",
            "restart-unit  a.service", " restart-unit a.service", "restart-unit a.service ",
            "restart-unit $(id).service", "restart-unit `id`.service", "restart-unit a.service\x00",
            "restart-unit --now a.service", "restart-unit -a.service", "restart-unit -- a.service",
            "restart-unit a.service b.service", "restart-unit a.service --user",
            "restart-unit ../../a.service", "restart-unit /etc/a.service", "restart-unit a.timer",
            "restart-unit a", "restart-unit .service", "restart-unit", "rerun-job", "rerun-job ",
            "restart-services now", "restart-services\n", "free-disk -f", "noop; id", "NOOP", "",
            "sh", "sh -c id", "bash", "scp -t /", "restart-unit a.service\r", "restart-unit ａ.service",
            "restart-unit " + "a" * 200 + ".service",
        ):
            self.assertIsNone(forced.parse(command, ALLOWED | {command}), repr(command))

    def test_an_unlisted_unit_is_refused(self):
        for command in ("restart-unit sshd.service", "rerun-job a.service", "restart-unit b.service"):
            self.assertIsNone(forced.parse(command, ALLOWED), command)

    def test_a_verb_not_allowed_on_this_host_is_refused(self):
        self.assertIsNone(forced.parse("free-disk", {"noop"}))
        self.assertIsNone(forced.parse("restart-services", set()))

    def test_unit_names_with_an_instance_pass(self):
        self.assertEqual(forced.parse("restart-unit a@b.service", {"restart-unit a@b.service"}),
                         ("restart-unit", "a@b.service"))


class Main(unittest.TestCase):
    def run_main(self, command, allowed="noop\nrestart-unit a.service\n"):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "allowed"
            path.write_text(allowed)
            env = {"SSH_ORIGINAL_COMMAND": command} if command is not None else {}
            with mock.patch.object(forced, "ALLOWED", str(path)), mock.patch.dict(os.environ, env, clear=True):
                return forced.main()

    def test_refusal_exits_2(self):
        for command in ("id", "restart-unit sshd.service", None, "restart-unit a.service; id"):
            with self.assertRaises(SystemExit) as caught:
                self.run_main(command)
            self.assertEqual(caught.exception.code, 2, command)

    def test_a_missing_allowed_file_refuses(self):
        with mock.patch.object(forced, "ALLOWED", "/nonexistent"), \
                mock.patch.dict(os.environ, {"SSH_ORIGINAL_COMMAND": "noop"}, clear=True):
            with self.assertRaises(SystemExit) as caught:
                forced.main()
        self.assertEqual(caught.exception.code, 2)

    def test_a_reboot_is_scheduled_through_sudo_with_a_fixed_argv(self):
        calls = []

        def fake(argv, **kwargs):
            calls.append(argv)
            return mock.Mock(returncode=0)
        with mock.patch.object(forced.subprocess, "run", fake):
            self.run_main("reboot", "reboot\nbooted\n")
        self.assertEqual(calls, [["/usr/bin/sudo", "-n", "--", "/usr/bin/systemd-run", "--on-active=5", "/usr/bin/systemctl", "reboot"]])

    def test_a_reboot_that_cannot_be_scheduled_exits_1(self):
        with mock.patch.object(forced.subprocess, "run", lambda argv, **kwargs: mock.Mock(returncode=1)):
            with self.assertRaises(SystemExit) as caught:
                self.run_main("reboot", "reboot\nbooted\n")
        self.assertEqual(caught.exception.code, 1)

    def test_a_reboot_is_refused_where_it_is_not_listed(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_main("reboot")
        self.assertEqual(caught.exception.code, 2)

    def test_when_it_started_is_read_with_no_privilege(self):
        files = {"/proc/sys/kernel/random/boot_id": "8f1c2d3e-0000-4000-8000-aaaaaaaaaaaa\n",
                 "/proc/1/stat": "1 (systemd (x) y) S 0 1 1 0 -1 4194560 1 2 3 4 5 6 7 8 20 0 1 0 4242 9 9 9\n"}
        with mock.patch("builtins.open", lambda path, *a, **k: mock.mock_open(read_data=files[path])()), \
                mock.patch.object(forced.subprocess, "run", side_effect=AssertionError("booted runs nothing")):
            self.assertEqual(forced.booted(), "8f1c2d3e-0000-4000-8000-aaaaaaaaaaaa:4242")

    def test_restart_uses_fixed_argv_through_sudo(self):
        calls = []

        def fake(argv, **kwargs):
            calls.append(argv)
            return mock.Mock(returncode=1 if argv[1] == "is-failed" else 0, stdout="active\n")
        with mock.patch.object(forced.subprocess, "run", fake):
            self.run_main("restart-unit a.service")
        sudo = ["/usr/bin/sudo", "-n", "--", "/usr/bin/systemctl"]
        self.assertEqual(calls[:2], [sudo + ["reset-failed", "a.service"], sudo + ["restart", "a.service"]])

    def test_a_unit_still_failed_exits_1(self):
        def fake(argv, **kwargs):
            return mock.Mock(returncode=0, stdout="failed\n")
        with mock.patch.object(forced.subprocess, "run", fake):
            with self.assertRaises(SystemExit) as caught:
                self.run_main("restart-unit a.service")
        self.assertEqual(caught.exception.code, 1)

    def test_a_rerun_clears_the_failed_state_first(self):
        calls = []

        def fake(argv, **kwargs):
            calls.append(argv[3:] if argv[0] == forced.SUDO[0] else argv)
            return mock.Mock(returncode=1 if "is-failed" in argv else 0, stdout="inactive\n")
        with mock.patch.object(forced.subprocess, "run", fake):
            self.run_main("rerun-job b.service", "rerun-job b.service\n")
        self.assertEqual(calls[:2], [["/usr/bin/systemctl", "reset-failed", "b.service"],
                                     ["/usr/bin/systemctl", "start", "b.service"]])

    def test_the_root_programs_are_exec_with_no_arguments(self):
        for verb, program in forced.PROGRAMS.items():
            with mock.patch.object(forced.os, "execv", side_effect=SystemExit(0)) as execv:
                with self.assertRaises(SystemExit):
                    self.run_main(verb, verb + "\n")
            execv.assert_called_once_with("/usr/bin/sudo", ["/usr/bin/sudo", "-n", "--", program])


class RestartPatched(unittest.TestCase):
    def test_services_are_read_from_batch_output(self):
        out = "NEEDRESTART-VER: 3.11\nNEEDRESTART-SVC: nginx.service\nNEEDRESTART-SVC: ssh.service\nNEEDRESTART-SESS: x @ y\n"
        self.assertEqual(patched.services(out), ["nginx.service", "ssh.service"])

    def test_the_services_that_carry_this_path_are_never_restarted(self):
        for unit in ("containerd.service", "runbook-engine.service", "service-desk.service", "responder.service",
                     "responder-web.service", "forgejo-runner.service", "forgejo-runner-x.service",
                     "networking.service"):
            self.assertTrue(patched.skipped(unit, []), unit)
        for unit in ("nginx.service", "pdns-recursor.service", "dnsdist.service", "myresponder.service"):
            self.assertFalse(patched.skipped(unit, []), unit)

    def test_needrestarts_own_never_list_is_honoured(self):
        text = "$nrconf{override_rc} = {\n    qr(^dbus) => 0,\n    qr(^getty@.+\\.service) => 0,\n    qr(^docker) => 0,\n    qr(^foo) => 1,\n};\n"
        with tempfile.TemporaryDirectory() as tmp:
            conf = pathlib.Path(tmp) / "needrestart.conf"
            conf.write_text(text)
            real_open, real_glob = open, patched.glob.glob
            with mock.patch.object(patched.glob, "glob", return_value=[]), \
                    mock.patch("builtins.open", lambda p, *a, **k: real_open(conf if "needrestart.conf" in str(p) else p, *a, **k)):
                never = patched.needrestart_never()
        for unit in ("dbus.service", "getty@tty1.service", "docker.service"):
            self.assertTrue(patched.skipped(unit, never), unit)
        self.assertFalse(patched.skipped("foo.service", never))

    def test_it_stops_at_the_first_unit_that_does_not_come_back(self):
        restarted = []

        def fake(argv, **kwargs):
            if argv[0] == "needrestart":
                return mock.Mock(stdout="NEEDRESTART-SVC: a.service\nNEEDRESTART-SVC: b.service\nNEEDRESTART-SVC: c.service\n")
            if argv[1] == "restart":
                restarted.append(argv[2])
            return mock.Mock(returncode=0)
        with mock.patch.object(patched.subprocess, "run", fake), \
                mock.patch.object(patched, "needrestart_never", return_value=[patched.re.compile("^dbus")]), \
                mock.patch.object(patched, "active", side_effect=lambda unit: unit != "b.service"):
            with self.assertRaises(SystemExit) as caught:
                patched.main()
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(restarted, ["a.service", "b.service"])

    def test_an_unreadable_never_list_restarts_nothing(self):
        calls = []

        def fake(argv, **kwargs):
            calls.append(argv)
            return mock.Mock(stdout="NEEDRESTART-SVC: dbus.service\nNEEDRESTART-SVC: nginx.service\n", returncode=0)
        with mock.patch.object(patched.subprocess, "run", fake), \
                mock.patch.object(patched, "needrestart_never", return_value=[]):
            with self.assertRaises(SystemExit) as caught:
                patched.main()
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(calls, [["needrestart", "-b"]])


if __name__ == "__main__":
    unittest.main()
