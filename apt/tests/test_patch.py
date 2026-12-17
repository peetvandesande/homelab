"""Tests for homelab-patch: the window, the desk, shadow, reboot and verify.

Run: python3 -m unittest discover -s apt/tests
The desk, systemd, apt and the reboot are stood in for; the decisions are real.
"""
import datetime
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import stat
import tempfile
import unittest
from unittest import mock

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "root/usr/local/sbin/homelab-patch"
loader = importlib.machinery.SourceFileLoader("homelab_patch", str(SCRIPT))
spec = importlib.util.spec_from_loader("homelab_patch", loader)
hp = importlib.util.module_from_spec(spec)
loader.exec_module(hp)


def paris(h, m=0):
    return datetime.datetime(2026, 12, 17, h, m, tzinfo=hp.PARIS).timestamp()


class Clock:
    """A clock that moves only when something sleeps, so retries take no real time."""

    def __init__(self, start):
        self.t = start

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


INST_SAMPLE = """\
Inst openssl [3.5.1-1] (3.5.1-1+deb13u1 Debian-Security:13/stable-security [amd64])
Inst pve-manager [9.0.1] (9.0.2 Proxmox:9/bookworm [all])
Inst libfoo (1.0 Debian:13.7/stable [amd64])
"""


class Parse(unittest.TestCase):
    def test_security_only(self):
        self.assertEqual(hp.parse_inst(INST_SAMPLE), ["openssl"])

    def test_all_origins(self):
        self.assertEqual(hp.parse_inst(INST_SAMPLE, security_only=False),
                         ["openssl", "pve-manager", "libfoo"])


class Window(unittest.TestCase):
    def test_no_latest_is_no_limit(self):
        with mock.patch.dict(hp.CONF, {"LATEST": ""}):
            hp.check_window(paris(23, 59))

    def test_up_to_latest(self):
        with mock.patch.dict(hp.CONF, {"LATEST": "05:55"}):
            hp.check_window(paris(5, 55))
            with self.assertRaisesRegex(hp.Refused, "after LATEST"):
                hp.check_window(paris(5, 56))


class Prometheus(unittest.TestCase):
    def answer(self, body):
        return mock.patch.object(hp.urllib.request, "urlopen",
                                 return_value=io.BytesIO(json.dumps(body).encode()))

    def run_check(self, body, now=paris(4, 30)):
        with mock.patch.dict(hp.CONF, {"HOST_NAME": "grafana", "PROMETHEUS_URL": "https://p:9090",
                                       "BACKUP_MAX_AGE_HOURS": "6"}), self.answer(body):
            hp.check_prometheus_backup(now)

    def result(self, *values):
        return {"status": "success", "data": {"result": [
            {"metric": {}, "value": [0, str(v)]} for v in values]}}

    def test_fresh(self):
        self.run_check(self.result(paris(4) - 3600))

    def test_stale(self):
        with self.assertRaisesRegex(hp.Refused, "hours old"):
            self.run_check(self.result(paris(4) - 7 * 3600))

    def test_no_series(self):
        with self.assertRaisesRegex(hp.Refused, "no backup"):
            self.run_check(self.result())

    def test_nan_is_not_fresh(self):
        with self.assertRaisesRegex(hp.Refused, "no backup"):
            self.run_check(self.result("NaN"))

    def test_unreachable(self):
        with mock.patch.dict(hp.CONF, {"PROMETHEUS_URL": "https://p:9090"}), \
             mock.patch.object(hp.urllib.request, "urlopen", side_effect=OSError("down")):
            with self.assertRaisesRegex(hp.Refused, "could not ask Prometheus"):
                hp.check_prometheus_backup(paris(4))


class Pve(unittest.TestCase):
    def test_stale_guest_refused(self):
        now = paris(4)
        with tempfile.TemporaryDirectory() as d:
            prom = pathlib.Path(d) / "backup.prom"
            prom.write_text(f'homelab_backup_last_success_timestamp_seconds{{vmid="1",guest="g1"}} {now - 30 * 3600}\n')
            with mock.patch.object(hp.subprocess, "run", return_value=mock.Mock(returncode=1)):
                with self.assertRaisesRegex(hp.Refused, "g1"):
                    hp.check_pve_backup(now, prom=str(prom))


class Wait(unittest.TestCase):
    def test_clears(self):
        clock = Clock(paris(5, 50))
        states = iter(["activating", "activating", "inactive"])
        with mock.patch.dict(hp.CONF, {"WAIT_UNITS": "offsite-backup.service"}), \
             mock.patch.object(hp, "unit_state", side_effect=lambda u: next(states)):
            hp.wait_units(clock, clock.sleep)
        self.assertEqual(clock.t, paris(5, 50) + 60)

    def test_never_clears(self):
        clock = Clock(paris(5, 50))
        with mock.patch.dict(hp.CONF, {"WAIT_UNITS": "offsite-backup.service"}), \
             mock.patch.object(hp, "unit_state", return_value="activating"):
            with self.assertRaisesRegex(hp.Refused, "20 minutes"):
                hp.wait_units(clock, clock.sleep)


class Base(unittest.TestCase):
    """Stands in for the desk, apt, systemd and the reboot, and records what happened."""

    BASE_CONF = {"MODE": "live", "HOST_NAME": "ruby", "LATEST": "05:00", "REBOOT": "true",
                 "BACKUP": "ovh", "UNITS": "nginx", "INTERFACES": "", "WAIT_UNITS": "",
                 "PEER_PROBES": "", "DESK_URL": "https://desk:9097", "DESK_CA": "/ca",
                 "PATCH_TOKEN": "t", "ACTION_COMMIT": "abc"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = pathlib.Path(self.tmp.name)
        self.d = d
        for name, value in (("STATE_DIR", str(d / "state")), ("PENDING", str(d / "state/pending.json")),
                            ("REQUIRED", str(d / "reboot-required")),
                            ("DPKG_LOGS", str(d / "uu-dpkg.log*"))):
            self.patch(hp, name, value)
        self.patch_dict(hp.CONF, dict(self.BASE_CONF), clear=True)
        self.calls = []
        self.security = ["openssl"]
        self.answers = {}
        self.clock = Clock(paris(4, 30))
        self.running = {"nginx", "sshd"}
        self.failed = set()
        self.unattended_rc = 0
        self.unattended_advance = 0
        self.action_fail = False
        self.write_fail = False
        self.close_failures = 0
        self.note_ok = True
        self.reboot_rc = 0
        self.services_after_install = None

        def stub(name, value=None, side_effect=None):
            m = mock.Mock(return_value=value, side_effect=side_effect)
            self.patch(hp, name, m)
            return m

        stub("apt_update", None, lambda: self.calls.append(("apt-update",)))
        stub("pending_names", None, lambda security_only: list(self.security) if security_only else ["openssl", "libfoo"])
        stub("check_backup", None)
        stub("check_peer", None)
        stub("wait_units", None)
        stub("failed_units", None, lambda: set(self.failed))
        stub("running_services", None, lambda: set(self.running))
        stub("system_state", "running")
        stub("unit_state", "active")
        stub("interface_up", True)
        stub("guests_down", [])
        stub("reboot_now", None, self._reboot)
        stub("unattended_upgrade", None, self._unattended)
        stub("action", None, self._action)
        stub("desk", None, self._desk)
        self.desk_mock = hp.desk

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        p.start()
        self.addCleanup(p.stop)

    def patch_dict(self, d, values, clear=False):
        p = mock.patch.dict(d, values, clear=clear)
        p.start()
        self.addCleanup(p.stop)

    def _reboot(self):
        self.calls.append(("reboot",))
        return self.reboot_rc

    def _unattended(self):
        self.calls.append(("unattended",))
        self.clock.sleep(self.unattended_advance)
        if self.services_after_install is not None:
            self.running = set(self.services_after_install)
        return self.unattended_rc

    def _action(self, who, *args):
        self.calls.append(("action", who[0], args))
        if self.action_fail and args[0] == "start":
            raise RuntimeError("journal")
        return "abc123" if args[0] == "start" else ""

    def _desk(self, path, body):
        self.calls.append(("desk", path, body))
        if path == "/change/note" and not self.note_ok:
            raise hp.DeskUnreachable("down")
        if path == "/change/close" and self.close_failures:
            self.close_failures -= 1
            return 503, {"reason": "busy"}
        queue = self.answers.get(path)
        if queue:
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        default = {"/change/open": (200, {"change": 7, "until": 0}),
                   "/change/close": (200, {"state": "closed"}),
                   "/change/note": (200, {})}
        return default[path]

    def require_reboot(self, *pkgs, security=True):
        (self.d / "reboot-required").write_text("*** System restart required ***\n")
        (self.d / "reboot-required.pkgs").write_text("".join(f"{p}\n" for p in pkgs))
        if security:
            (self.d / "uu-dpkg.log").write_text("".join(f"Unpacking {p}:amd64 (1.0) ...\n" for p in pkgs))

    def run_patch(self, manual=None):
        return hp.run(manual, clock=self.clock, sleep=self.clock.sleep)

    def calls_of(self, kind):
        return [c for c in self.calls if c[0] == kind]

    def desk_paths(self):
        return [c[1] for c in self.calls_of("desk")]

    def ends(self):
        """(outcome, detail) of every action-log end, in order."""
        return [(c[2][4], c[2][-1]) for c in self.calls_of("action") if c[2][0] == "end"]

    def pending(self):
        return json.loads(pathlib.Path(hp.PENDING).read_text())


class Conditions(Base):
    def test_outside_latest_is_refused(self):
        self.clock.t = paris(5, 30)
        self.assertEqual(self.run_patch(), 0)
        self.assertEqual(self.desk_paths(), [])
        self.assertEqual(self.calls_of("unattended"), [])
        outcome, detail = self.ends()[0][0], self.calls_of("action")[-1][2][-1]
        self.assertEqual(outcome, "refused")
        self.assertIn("after LATEST", detail)

    def test_each_condition_refuses(self):
        cases = {
            "backup": ("check_backup", hp.Refused("no backup tonight for ruby")),
            "peer": ("check_peer", hp.Refused("the other server is not answering")),
            "wait": ("wait_units", hp.Refused("offsite-backup.service still running after 20 minutes")),
        }
        for label, (name, error) in cases.items():
            with self.subTest(label):
                self.calls.clear()
                with mock.patch.object(hp, name, side_effect=error):
                    self.assertEqual(self.run_patch(), 0)
                self.assertEqual(self.desk_paths(), [])
                self.assertEqual(self.calls_of("unattended"), [])
                self.assertEqual(self.calls_of("reboot"), [])
                self.assertEqual(self.ends()[-1][0], "refused")

    def test_a_mirror_being_away_is_a_refusal(self):
        with mock.patch.object(hp, "apt_update", side_effect=RuntimeError("apt-get update failed")):
            self.assertEqual(self.run_patch(), 0)
        self.assertEqual(self.ends()[-1][0], "refused")
        self.assertEqual(self.desk_paths(), [])

    def test_refusal_not_written_means_nothing_happens(self):
        self.action_fail = True
        self.clock.t = paris(5, 30)
        self.assertEqual(self.run_patch(), 1)
        self.assertEqual(self.desk_paths(), [])
        self.assertEqual(self.calls_of("unattended"), [])


class Nothing(Base):
    def test_nothing_to_do_live_runs_unattended_and_records_nothing(self):
        self.security = []
        self.assertEqual(self.run_patch(), 0)
        self.assertEqual(self.calls_of("unattended"), [("unattended",)])
        self.assertEqual(self.calls_of("action"), [])
        self.assertEqual(self.desk_paths(), [])

    def test_nothing_to_do_shadow_does_nothing(self):
        self.security = []
        self.patch_dict(hp.CONF, {"MODE": "shadow"})
        self.assertEqual(self.run_patch(), 0)
        self.assertEqual(self.calls_of("unattended"), [])
        self.assertEqual(self.calls_of("action"), [])

    def test_a_reboot_this_host_may_not_do_opens_no_change(self):
        self.security = []
        self.patch_dict(hp.CONF, {"REBOOT": "false"})
        self.require_reboot("libc6")
        self.assertEqual(self.run_patch(), 0)
        self.assertEqual(self.desk_paths(), [])

    def test_a_manual_reboot_is_not_ours(self):
        self.security = []
        self.require_reboot("proxmox-kernel-6.17", security=False)
        self.assertEqual(self.run_patch(), 0)
        self.assertEqual(self.calls_of("action"), [])


class Shadow(Base):
    def test_shadow_has_no_side_effects(self):
        self.patch_dict(hp.CONF, {"MODE": "shadow"})
        self.require_reboot("libc6")
        self.assertEqual(self.run_patch(), 0)
        self.assertEqual(self.desk_paths(), [])
        self.assertEqual(self.calls_of("unattended"), [])
        self.assertEqual(self.calls_of("reboot"), [])
        self.assertFalse(os.path.exists(hp.PENDING))
        self.assertEqual([c[2][0] for c in self.calls_of("action")], ["start", "end"])
        self.assertEqual(self.ends()[0][0], "shadow")

    def test_shadow_text_names_packages_and_reboot(self):
        self.patch_dict(hp.CONF, {"MODE": "shadow"})
        self.run_patch()
        detail = self.calls_of("action")[-1][2][-1]
        self.assertIn("openssl", detail)


class Desk(Base):
    def test_409_retry_then_open(self):
        self.answers["/change/open"] = [(409, {"retry": True, "reason": "busy"}), (200, {"change": 9})]
        self.run_patch()
        self.assertEqual(self.desk_paths().count("/change/open"), 2)
        self.assertEqual(self.calls_of("unattended"), [("unattended",)])
        self.assertTrue(os.path.exists(hp.PENDING) is False)  # closed and forgotten

    def test_409_retry_stops_at_latest(self):
        self.answers["/change/open"] = [(409, {"retry": True, "reason": "busy"})] * 100
        self.assertEqual(self.run_patch(), 0)
        attempts = self.desk_paths().count("/change/open")
        self.assertGreater(attempts, 2)
        self.assertLessEqual(self.clock.t, paris(5, 0) + hp.DESK_RETRY)
        self.assertEqual(self.calls_of("unattended"), [])
        self.assertEqual(self.ends()[-1][0], "refused")

    def test_409_without_retry_is_refused_at_once(self):
        self.answers["/change/open"] = [(409, {"retry": False, "reason": "not now"})]
        self.run_patch()
        self.assertEqual(self.desk_paths(), ["/change/open"])
        self.assertEqual(self.calls_of("unattended"), [])

    def test_other_answers_refuse(self):
        for status in (429, 503, 401, 400):
            with self.subTest(status=status):
                self.calls.clear()
                self.answers["/change/open"] = [(status, {"reason": "no"})]
                self.run_patch()
                self.assertEqual(self.calls_of("unattended"), [])
                self.assertEqual(self.ends()[-1][0], "refused")

    def test_desk_unreachable_refuses(self):
        self.answers["/change/open"] = [hp.DeskUnreachable("timed out")]
        self.run_patch()
        self.assertEqual(self.calls_of("unattended"), [])
        self.assertEqual(self.ends()[-1][0], "refused")

    def test_pending_unwritable_closes_failed(self):
        with mock.patch.object(hp, "write_pending", side_effect=OSError("disk full")):
            self.run_patch()
        self.assertEqual(self.calls_of("unattended"), [])
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertEqual(close["outcome"], "failed")


class Install(Base):
    def test_no_reboot_verifies_and_closes_succeeded(self):
        self.assertEqual(self.run_patch(), 0)
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertEqual(close["outcome"], "succeeded")
        self.assertEqual(self.calls_of("reboot"), [])
        self.assertFalse(os.path.exists(hp.PENDING))
        self.assertEqual(self.ends()[-1][0], "succeeded")

    def test_pending_file_is_private_and_written_before_install(self):
        seen = {}

        def check_mode():
            seen["mode"] = stat.S_IMODE(os.stat(hp.PENDING).st_mode)
            seen["data"] = json.loads(pathlib.Path(hp.PENDING).read_text())
            return 0
        with mock.patch.object(hp, "unattended_upgrade", side_effect=check_mode):
            self.run_patch()
        self.assertEqual(seen["mode"], 0o600)
        self.assertEqual(seen["data"]["change"], 7)
        self.assertEqual(seen["data"]["packages"], ["openssl"])
        self.assertIn("nginx", seen["data"]["running_before"])

    def test_install_failure_is_verified_and_closed_failed(self):
        self.unattended_rc = 100
        self.require_reboot("libc6")
        self.run_patch()
        self.assertEqual(self.calls_of("reboot"), [])
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertEqual(close["outcome"], "failed")
        self.assertIn("unattended-upgrade exited 100", close["detail"])
        self.assertEqual(self.ends()[-1][0], "failed")

    def test_reboot_path_notes_then_reboots_without_closing(self):
        self.require_reboot("libc6")
        self.assertEqual(self.run_patch(), 0)
        paths = self.desk_paths()
        self.assertIn("/change/note", paths)
        self.assertNotIn("/change/close", paths)
        self.assertEqual(self.calls_of("reboot"), [("reboot",)])
        self.assertTrue(self.pending()["rebooted"])

    def test_reboot_refused_when_not_allowed(self):
        self.patch_dict(hp.CONF, {"REBOOT": "false"})
        self.require_reboot("libc6")
        self.run_patch()
        self.assertEqual(self.calls_of("reboot"), [])
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertEqual(close["outcome"], "succeeded")
        self.assertIn("not allowed", close["detail"])

    def test_reboot_not_done_for_a_manual_cause(self):
        self.security = ["libc6"]
        self.require_reboot("proxmox-kernel-6.17", security=False)
        (self.d / "uu-dpkg.log").write_text("Unpacking libc6:amd64 (1.0) ...\n")
        self.run_patch()
        self.assertEqual(self.calls_of("reboot"), [])
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertIn("not done", close["detail"])

    def test_reboot_after_latest_is_not_done(self):
        self.unattended_advance = 15 * 60
        self.clock.t = paris(4, 50)  # the install takes it past LATEST (05:00)
        self.require_reboot("libc6")
        self.run_patch()
        self.assertEqual(self.calls_of("reboot"), [])
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertIn("after LATEST", close["detail"])

    def test_note_failure_blocks_reboot_and_closes_failed(self):
        self.note_ok = False
        self.require_reboot("libc6")
        self.run_patch()
        self.assertEqual(self.calls_of("reboot"), [])
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertEqual(close["outcome"], "failed")

    def test_reboot_command_failure_is_closed_failed(self):
        self.reboot_rc = 1
        self.require_reboot("libc6")
        self.run_patch()
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertEqual(close["outcome"], "failed")
        self.assertIn("systemctl reboot failed", close["detail"])


class Verify(Base):
    def test_service_that_does_not_return(self):
        self.services_after_install = set()
        self.run_patch()
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertEqual(close["outcome"], "failed")
        self.assertIn("not running again: nginx", close["detail"])
        self.assertEqual(self.ends()[-1][0], "failed")

    def test_new_failed_unit(self):
        self.unattended_advance = 0
        with mock.patch.object(hp, "failed_units", side_effect=[set(), {"foo.service"}]):
            self.run_patch()
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertIn("failed: foo.service", close["detail"])

    def test_pre_existing_failure_is_not_new(self):
        self.failed = {"openipmi.service"}
        self.run_patch()
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertEqual(close["outcome"], "succeeded")

    def test_reboot_still_required_after_reboot_fails(self):
        self.require_reboot("libc6")
        self.run_patch()
        pending = self.pending()
        self.assertTrue(pending["rebooted"])
        # Simulate the verify run after boot: the reboot is still pending.
        hp.verify(clock=self.clock, sleep=self.clock.sleep)
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][-1][2]
        self.assertEqual(close["outcome"], "failed")
        self.assertIn("a reboot is still required", close["detail"])

    def test_close_retries_then_delivers(self):
        self.close_failures = 2
        self.run_patch()
        self.assertEqual(self.desk_paths().count("/change/close"), 3)
        self.assertFalse(os.path.exists(hp.PENDING))
        self.assertEqual(self.ends()[-1][0], "succeeded")

    def test_close_never_delivered_keeps_pending_and_exits_1(self):
        self.close_failures = 10_000
        rc = self.run_patch()
        self.assertEqual(rc, 1)
        self.assertTrue(os.path.exists(hp.PENDING))
        self.assertEqual(self.ends()[-1][0], "failed")

    def test_resume_from_pending_file(self):
        pathlib.Path(hp.STATE_DIR).mkdir(parents=True, exist_ok=True)
        pathlib.Path(hp.PENDING).write_text(json.dumps({
            "id": "old1", "change": 9, "host": "ruby", "packages": ["libc6"], "actor": "homelab-patch",
            "trigger": "timer: security patch window", "manual": False, "time": 0,
            "failed_before": [], "running_before": ["nginx"], "rebooted": True,
            "reboot_note": "", "blocked": ""}))
        self.assertEqual(hp.verify(clock=self.clock, sleep=self.clock.sleep), 0)
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertEqual(close["change"], 9)
        self.assertEqual(close["outcome"], "succeeded")
        self.assertFalse(os.path.exists(hp.PENDING))
        self.assertEqual(self.ends()[-1][0], "succeeded")

    def test_verify_without_pending_does_nothing(self):
        self.assertEqual(hp.verify(clock=self.clock, sleep=self.clock.sleep), 0)
        self.assertEqual(self.calls, [])

    def stale_pending(self):
        pathlib.Path(hp.STATE_DIR).mkdir(parents=True, exist_ok=True)
        pathlib.Path(hp.PENDING).write_text(json.dumps({"id": "x", "change": 3, "rebooted": False}))

    def test_a_stale_pending_is_closed_before_a_new_change_is_opened(self):
        self.stale_pending()
        self.run_patch()
        self.assertEqual(self.desk_paths()[:2], ["/change/close", "/change/open"])
        self.assertEqual(self.calls_of("desk")[0][2]["change"], 3)

    def test_a_stale_pending_that_cannot_be_closed_blocks_the_run(self):
        self.stale_pending()
        self.require_reboot("libc6")
        self.close_failures = 10_000
        self.assertEqual(self.run_patch(), 1)
        self.assertNotIn("/change/open", self.desk_paths())
        self.assertEqual(self.calls_of("unattended"), [])
        self.assertEqual(self.calls_of("reboot"), [])

    def test_a_change_the_desk_does_not_know_is_let_go(self):
        self.stale_pending()
        self.answers["/change/close"] = [(404, {"reason": "unknown"})]
        self.assertEqual(hp.verify(clock=self.clock, sleep=self.clock.sleep), 0)
        self.assertFalse(os.path.exists(hp.PENDING))

    def test_a_held_package_is_not_reported_as_installed(self):
        self.security = ["openssl", "curl"]
        with mock.patch.object(hp, "pending_names", side_effect=[["openssl", "curl"], ["curl"]]):
            self.run_patch()
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertIn("installed 1 security update(s): openssl; NOT installed: curl", close["detail"])


class Settings(unittest.TestCase):
    def test_a_run_by_hand_reads_the_same_settings_as_systemd(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(hp.CONF, {"LATEST": "01:00"}, clear=True):
            f = pathlib.Path(d) / "patch.env"
            f.write_text("# note\nMODE=live\nUNITS=\"nginx ssh\"\nLATEST=05:00\nKEY='a=b'\n")
            hp.load_settings(str(f))
            self.assertEqual((hp.CONF["MODE"], hp.CONF["UNITS"], hp.CONF["LATEST"], hp.CONF["KEY"]),
                             ("live", "nginx ssh", "01:00", "a=b"))

    def test_only_services_that_start_at_boot_are_expected_back(self):
        listing = "nginx.service loaded active running x\nsystemd-hostnamed.service loaded active running x\n"
        def run(cmd, **kw):
            if cmd[1] == "list-units":
                return mock.Mock(stdout=listing)
            return mock.Mock(stdout="enabled\n" if cmd[-1] == "nginx.service" else "static\n")
        with mock.patch.object(hp.subprocess, "run", side_effect=run):
            self.assertEqual(hp.running_services(), {"nginx.service"})

    def test_a_manual_run_accepts_last_nights_backup(self):
        with mock.patch.dict(hp.CONF, {"BACKUP": "prometheus"}), \
             mock.patch.object(hp, "check_prometheus_backup") as check:
            hp.check_backup(1, manual=True)
            hp.check_backup(1)
        self.assertEqual(check.call_args_list, [mock.call(1, max_age=26 * 3600), mock.call(1)])


class Manual(Base):
    def test_manual_skips_time_and_install_but_reboots_when_required(self):
        self.patch_dict(hp.CONF, {"LATEST": "04:20"})
        self.clock.t = paris(7, 0)
        self.require_reboot("proxmox-kernel-6.17", security=False)
        with mock.patch.dict(os.environ, {"SUDO_USER": "peet"}):
            self.assertEqual(self.run_patch("kernel swap"), 0)
        self.assertEqual(self.calls_of("unattended"), [])
        self.assertEqual(self.calls_of("reboot"), [("reboot",)])
        opened = [c for c in self.calls_of("desk") if c[1] == "/change/open"][0][2]
        self.assertIn("owner's upgrade", opened["reason"])
        self.assertEqual(self.calls_of("action")[0][1], "peet")
        self.assertEqual(self.pending()["actor"], "peet")
        self.assertEqual(self.pending()["trigger"], "manual: kernel swap")

    def test_manual_without_reboot_closes(self):
        self.run_patch("config change")
        self.assertEqual(self.calls_of("unattended"), [])
        self.assertEqual(self.calls_of("reboot"), [])
        close = [c for c in self.calls_of("desk") if c[1] == "/change/close"][0][2]
        self.assertEqual(close["outcome"], "succeeded")

    def test_manual_shadow_calls_no_desk(self):
        self.patch_dict(hp.CONF, {"MODE": "shadow"})
        self.require_reboot("proxmox-kernel-6.17", security=False)
        self.run_patch("kernel swap")
        self.assertEqual(self.desk_paths(), [])
        self.assertEqual(self.calls_of("reboot"), [])
        self.assertEqual(self.ends()[-1][0], "shadow")

    def test_manual_still_checks_backup(self):
        with mock.patch.object(hp, "check_backup", side_effect=hp.Refused("no backup")):
            self.run_patch("kernel swap")
        self.assertEqual(self.desk_paths(), [])
        self.assertEqual(self.ends()[-1][0], "refused")


if __name__ == "__main__":
    unittest.main()
