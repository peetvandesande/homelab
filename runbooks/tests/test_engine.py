"""Tests for the runbook engine's matching. Run: python3 -m unittest discover -s runbooks/tests"""
import datetime
import importlib.machinery
import importlib.util
import json
import pathlib
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1] / "root"
loader = importlib.machinery.SourceFileLoader("engine", str(ROOT / "usr/local/bin/runbook-engine"))
spec = importlib.util.spec_from_loader("engine", loader)
engine = importlib.util.module_from_spec(spec)
loader.exec_module(engine)

RULES = engine.load_rules(ROOT / "etc/runbook/rules.toml")


def failed_unit(instance="delphi.home:9100", name="rpz-update.service"):
    return {"alertname": "systemd unit failed", "instance": instance, "name": name}


class ShippedRules(unittest.TestCase):
    def test_every_rule_an_alert_matches_is_live(self):
        # The owner decided on 16 December 2026 that all of them act from day one.
        self.assertTrue(RULES)
        self.assertEqual({rule["mode"] for rule in RULES if "alert" in rule}, {"live"})

    def test_the_rest_wait_for_an_approval_and_say_what_they_risk(self):
        waiting = [rule for rule in RULES if "alert" not in rule]
        self.assertEqual([rule["name"] for rule in waiting], ["restart-core-unit", "reboot-guest"])
        for rule in waiting:
            self.assertEqual(rule["mode"], "approval")
            self.assertTrue(all(rule[field].strip() for field in ("impact", "backout", "checks")))

    def test_no_daemon_a_service_is_restarts_unasked(self):
        core = next(r for r in RULES if r["name"] == "restart-core-unit")["units"]
        unasked = next(r for r in RULES if r["name"] == "restart-failed-unit")["units"]
        for host, units in core.items():
            self.assertFalse(set(units) & set(unasked.get(host, [])), host)

    def test_a_reboot_is_for_the_containers_the_runner_reaches_and_never_for_where_the_engine_runs(self):
        rule = next(r for r in RULES if r["name"] == "reboot-guest")
        self.assertEqual((rule["runbook"], rule["mode"]), ("reboot", "approval"))
        self.assertEqual(set(rule["hosts"]), {"themis", "delphi", "pythia", "prometheus", "grafana", "loki", "moby",
                                              "jellyfin", "navidrome", "forgejo", "glpi"})
        self.assertFalse(set(rule["hosts"]) & {"lexie", "talos", "metis", "hermes", "pistis", "lenora", "ruby", "jennie"})
        self.assertEqual([r["name"] for r in RULES if r["runbook"] == "reboot"], ["reboot-guest"])

    def test_every_rule_has_a_one_line_description(self):
        for rule in RULES:
            self.assertTrue(rule["description"].strip(), rule["name"])

    def test_the_glpi_agent_is_restartable_where_the_runner_reaches(self):
        rule = next(r for r in RULES if r["name"] == "restart-failed-unit")
        hosts = {h for h, units in rule["units"].items() if "homelab-glpi-agent.service" in units}
        self.assertEqual(hosts, {"themis", "delphi", "pythia", "prometheus", "grafana", "loki", "moby",
                                 "jellyfin", "navidrome", "forgejo", "glpi", "metis"})

    def test_the_targets_never_include_the_ca_the_hypervisor_or_outside(self):
        for rule in RULES:
            named = {rule["host"]} if "host" in rule else set(rule.get("hosts", rule.get("units", {})))
            self.assertFalse(named & {"pistis", "lenora", "ruby", "jennie"}, rule["name"])


class Matching(unittest.TestCase):
    def test_allowed_unit(self):
        decision = engine.decide(RULES, failed_unit())
        self.assertTrue(decision["allowed"])
        self.assertEqual((decision["host"], decision["unit"]), ("delphi", "rpz-update.service"))

    def test_unlisted_alert_has_no_rule(self):
        self.assertIsNone(engine.decide(RULES, {"alertname": "Host down"}))

    def test_title_must_match_exactly(self):
        for name in ("systemd unit failed ", "SYSTEMD UNIT FAILED", "systemd unit failed; reboot"):
            self.assertIsNone(engine.decide(RULES, {"alertname": name}), name)

    def test_unit_on_the_wrong_host_is_refused(self):
        self.assertFalse(engine.decide(RULES, failed_unit("moby.home:9100"))["allowed"])

    def test_unlisted_unit_is_refused(self):
        self.assertFalse(engine.decide(RULES, failed_unit(name="sshd.service"))["allowed"])

    def test_disk_rule_leaves_out_the_ca_and_the_hypervisor(self):
        for host in ("pistis", "lenora", "ruby", "jennie"):
            labels = {"alertname": "Root filesystem nearly full", "instance": f"{host}.home:9100"}
            self.assertFalse(engine.decide(RULES, labels)["allowed"], host)

    def test_service_restarts_cover_the_dns_stack(self):
        for host in ("themis", "delphi", "pythia"):
            labels = {"alertname": "Patched but not running the patch", "instance": f"{host}.home:9100"}
            decision = engine.decide(RULES, labels)
            self.assertEqual(decision["rule"]["runbook"], "restart-services")
            self.assertTrue(decision["allowed"], host)

    def test_service_restarts_leave_out_the_ca_the_hypervisor_and_outside(self):
        for host in ("pistis", "lenora", "ruby", "jennie"):
            labels = {"alertname": "Patched but not running the patch", "instance": f"{host}.home:9100"}
            self.assertFalse(engine.decide(RULES, labels)["allowed"], host)

    def test_fixed_host_ignores_the_labels(self):
        labels = {"alertname": "Blocklist feed is stale", "instance": "moby.home:9100"}
        decision = engine.decide(RULES, labels)
        self.assertEqual((decision["host"], decision["unit"]), ("delphi", "rpz-update.service"))


class HostileInput(unittest.TestCase):
    def test_injection_in_the_unit_is_refused_and_cleaned(self):
        decision = engine.decide(RULES, failed_unit(name="rpz-update.service; rm -rf /"))
        self.assertFalse(decision["allowed"])
        self.assertNotIn(" ", decision["unit"])
        self.assertNotIn(";", decision["unit"])

    def test_injection_in_the_instance_is_refused(self):
        for instance in ("delphi.home:9100;reboot", "delphi.home:9100\n", "$(reboot).home:9100", "../delphi.home:9100"):
            decision = engine.decide(RULES, failed_unit(instance=instance))
            self.assertFalse(decision["allowed"], instance)
            self.assertRegex(decision["host"], r"^[A-Za-z0-9_.@:?-]*$")

    def test_long_values_are_truncated(self):
        decision = engine.decide(RULES, failed_unit(name="x" * 5000))
        self.assertLessEqual(len(decision["unit"]), 80)

    def test_labels_of_the_wrong_type(self):
        for value in (None, 7, ["x"], {"a": 1}):
            self.assertIsNone(engine.decide(RULES, {"alertname": value}))
            self.assertFalse(engine.decide(RULES, failed_unit(name=value))["allowed"])
            self.assertFalse(engine.decide(RULES, failed_unit(instance=value))["allowed"])

    def test_malformed_alerts_queue_nothing(self):
        for alerts in (None, "x", 7, [None], ["x"], [{"status": "firing"}], [{"status": "firing", "labels": "x"}]):
            self.assertEqual(engine.accept(RULES, alerts), 0, alerts)

    def test_resolved_alerts_queue_nothing(self):
        self.assertEqual(engine.accept(RULES, [{"status": "resolved", "labels": failed_unit()}]), 0)


class Validation(unittest.TestCase):
    def rule(self, **changes):
        rule = {"name": "a", "alert": "b", "runbook": "noop", "mode": "shadow", "host": "lexie",
                "description": "d"}
        rule.update(changes)
        return rule

    def test_a_good_rule_passes(self):
        engine.validate([self.rule()])

    def test_shadow_and_live_are_accepted(self):
        engine.validate([self.rule(mode="shadow")])
        engine.validate([self.rule(mode="live")])

    def test_a_rule_that_waits_for_an_approval(self):
        waits = dict(self.rule(mode="approval", impact="i", backout="b", checks="c"))
        del waits["alert"]
        engine.validate([waits, dict(waits, name="other")])      # no alert, so two cannot clash over one
        for bad in (dict(waits, alert="b"), {k: v for k, v in waits.items() if k != "impact"},
                    dict(waits, backout=""), dict(waits, checks="two\nlines")):
            with self.assertRaises(ValueError, msg=bad):
                engine.validate([bad])
        with self.assertRaises(ValueError):                      # a rule an alert matches needs its alert
            engine.validate([{k: v for k, v in self.rule().items() if k != "alert"}])

    def test_a_reboot_always_waits_for_an_approval(self):
        waits = dict(self.rule(mode="approval", runbook="reboot", impact="i", backout="b", checks="c"))
        del waits["alert"]
        engine.validate([waits])
        for mode in ("live", "shadow"):
            with self.assertRaises(ValueError, msg=mode):
                engine.validate([self.rule(mode=mode, runbook="reboot")])

    def test_any_other_mode_is_refused(self):
        for mode in ("Live", "off", "", None, True):
            with self.assertRaises(ValueError, msg=repr(mode)):
                engine.validate([self.rule(mode=mode)])

    def test_a_description_is_required_and_one_line(self):
        for description in (None, "", "two\nlines"):
            with self.assertRaises(ValueError):
                engine.validate([self.rule(description=description)])

    def test_a_unit_runbook_needs_a_unit(self):
        with self.assertRaises(ValueError):
            engine.validate([self.rule(runbook="rerun-job")])

    def test_unknown_runbook(self):
        with self.assertRaises(ValueError):
            engine.validate([self.rule(runbook="rm-everything")])

    def test_two_rules_for_one_alert(self):
        with self.assertRaises(ValueError):
            engine.validate([self.rule(), self.rule(name="c")])

    def test_a_name_used_twice(self):
        with self.assertRaises(ValueError):
            engine.validate([self.rule(), self.rule(alert="c")])

    def test_needs_exactly_one_target_kind(self):
        with self.assertRaises(ValueError):
            engine.validate([self.rule(hosts=["lexie"])])


class Sandbox(unittest.TestCase):
    """The engine with its files in a temporary directory, a stand-in action log and no ssh."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.records = self.dir / "records"
        self.log_ok = self.dir / "log-ok"
        self.log_ok.touch()
        stub = self.dir / "action-log"
        # start prints an id; every call is appended to records. Fails while log-ok is gone.
        stub.write_text('#!/bin/sh\n[ -e "%s" ] || exit 1\necho "$@ | $ACTION_TRIGGER" >> "%s"\n'
                        '[ "$1" = start ] && echo abc123\nexit 0\n' % (self.log_ok, self.records))
        stub.chmod(0o755)
        (self.dir / "addresses").write_text("delphi 192.168.8.51\nlexie 192.168.8.24\nthemis 192.168.8.50\n")
        for name, value in (("ACTION_LOG", str(stub)), ("RUNS", str(self.dir / "runs.json")),
                            ("STATE", str(self.dir / "seen.json")), ("ADDRESSES", str(self.dir / "addresses")),
                            ("COMMIT", str(self.dir / "commit"))):
            patcher = mock.patch.object(engine, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.ssh = []

        def fake_run(argv, **kwargs):
            if argv[0] == "ssh":
                self.ssh.append(argv)
                self.timeouts.append(kwargs.get("timeout"))
                if self.timeout:
                    raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
                return subprocess.CompletedProcess(argv, self.code, stdout=self.output)
            return real_run(argv, **kwargs)

        self.code, self.output, self.timeout, self.timeouts = 0, "done\n", False, []
        real_run = subprocess.run
        patcher = mock.patch.object(engine.subprocess, "run", fake_run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def rule(self, name):
        return next(r for r in RULES if r["name"] == name)

    def decision(self, name="rerun-blocklist-stale", mode="live", **changes):
        rule = dict(self.rule(name), mode=mode)
        found = {"rule": rule, "host": rule.get("host", "delphi"), "unit": rule.get("unit", ""), "allowed": True}
        found.update(changes)
        return found


class Live(Sandbox):
    def test_success_is_logged_start_then_end(self):
        outcome, detail, action_id = engine.perform(self.decision(), "alert x 1")
        self.assertEqual((outcome, action_id), ("succeeded", "abc123"))
        lines = self.records.read_text().splitlines()
        self.assertTrue(lines[0].startswith("start "))
        self.assertTrue(lines[1].startswith("end abc123 "))
        self.assertIn("succeeded", lines[1])
        self.assertEqual(len(self.ssh), 1)

    def test_a_failing_runbook_is_recorded_failed_with_its_tail(self):
        self.code, self.output = 1, "one\ntwo\n"
        outcome, detail, _ = engine.perform(self.decision(), "t")
        self.assertEqual(outcome, "failed")
        self.assertEqual(detail, "exit 1: one | two")

    def test_if_the_start_cannot_be_written_nothing_runs(self):
        self.log_ok.unlink()
        with self.assertRaises(engine.LogError):
            engine.perform(self.decision(), "t")
        self.assertEqual(self.ssh, [])
        self.assertFalse(self.records.exists())

    def test_a_missing_address_fails_without_ssh(self):
        outcome, detail, _ = engine.perform(self.decision(host="moby"), "t")
        self.assertEqual(outcome, "failed")
        self.assertEqual(self.ssh, [])

    def test_a_timeout_is_a_failure(self):
        self.timeout = True
        outcome, detail, _ = engine.perform(self.decision(), "t")
        self.assertEqual(outcome, "failed")
        self.assertIn("10 minutes", detail)

    def test_the_timeout_is_ten_minutes(self):
        engine.perform(self.decision(), "t")
        self.assertEqual(self.timeouts, [600])

    def test_remote_output_is_cleaned_and_capped(self):
        self.output = "\x1b[31mred\x00\n" + "x" * 5000
        _, detail, _ = engine.perform(self.decision(), "t")
        self.assertLessEqual(len(detail), 330)
        self.assertNotRegex(detail, r"[^\x20-\x7e]")

    def test_refused_target_does_not_run(self):
        outcome, _, _ = engine.perform(self.decision(allowed=False), "t")
        self.assertEqual(outcome, "refused")
        self.assertEqual(self.ssh, [])

    def test_shadow_records_and_does_not_run(self):
        outcome, detail, _ = engine.perform(self.decision(mode="shadow"), "t")
        self.assertEqual((outcome, detail), ("shadow", "would run rerun-job rpz-update.service"))
        self.assertEqual(self.ssh, [])

    def test_shadow_does_not_use_the_daily_limit(self):
        for _ in range(5):
            engine.perform(self.decision(mode="shadow"), "t")
        self.assertEqual(engine.perform(self.decision(), "t")[0], "succeeded")


class Reboot(Sandbox):
    """A reboot is asked of the guest, which only schedules it; a new start time is the proof."""

    A, B = "8f1c2d3e-0000-4000-8000-aaaaaaaaaaaa:4242", "8f1c2d3e-0000-4000-8000-aaaaaaaaaaaa:99999"

    def setUp(self):
        super().setUp()
        self.answers, self.asked, self.now = [], [], 0.0

        def once(address, command, timeout):
            self.asked.append((address, command, timeout))
            return self.answers.pop(0) if self.answers else (255, "ssh: connect to host: Connection refused")
        patcher = mock.patch.object(engine, "ssh_once", once)
        patcher.start()
        self.addCleanup(patcher.stop)

    def sleep(self, seconds):
        self.now += seconds

    def reboot(self):
        return engine.reboot_remote("192.168.8.60", sleep=self.sleep, clock=lambda: self.now)

    def test_it_is_back_when_it_names_another_start(self):
        self.answers = [(0, self.A), (0, "rebooting in 5 seconds"), (255, "Connection refused"), (0, self.A), (0, self.B)]
        self.assertEqual(self.reboot(), ("succeeded", "rebooted, and back 30 seconds after it was asked"))
        self.assertEqual([c for _, c, _ in self.asked], ["booted", "reboot", "booted", "booted", "booted"])
        self.assertEqual({a for a, _, _ in self.asked}, {"192.168.8.60"})

    def test_one_that_does_not_come_back_has_failed_after_four_minutes(self):
        self.answers = [(0, self.A), (0, "rebooting in 5 seconds")]
        self.assertEqual(self.reboot(), ("failed", "not back 4 minutes after its reboot was asked for"))
        self.assertEqual(self.now, 240)

    def test_one_that_answers_with_the_same_start_never_rebooted(self):
        self.answers = [(0, self.A), (0, "rebooting in 5 seconds")] + [(0, self.A)] * 30
        self.assertEqual(self.reboot()[0], "failed")

    def test_one_that_cannot_say_when_it_started_is_not_rebooted(self):
        for answer in ((2, "refused: not an allowed command"), (0, "yesterday"), (None, "no result after 30 seconds")):
            self.answers, self.asked = [answer], []
            outcome, detail = self.reboot()
            self.assertEqual((outcome, [c for _, c, _ in self.asked]), ("failed", ["booted"]), answer)
            self.assertIn("so it was not rebooted", detail)

    def test_a_reboot_the_guest_refuses_is_a_failure_and_nothing_is_waited_for(self):
        self.answers = [(0, self.A), (1, "the reboot could not be scheduled")]
        self.assertEqual(self.reboot(), ("failed", "exit 1: the reboot could not be scheduled"))
        self.assertEqual(self.now, 0)

    def test_what_the_guest_prints_cannot_pass_for_a_start(self):
        self.answers = [(0, self.A), (0, "ok"), (0, self.B + " $(id)"), (0, "x" * 500)]
        self.assertEqual(self.reboot()[0], "failed")

    def test_the_engine_reboots_for_the_rule_and_nothing_else(self):
        (self.dir / "addresses").write_text("moby 192.168.8.27\n")
        rule = dict(self.rule("reboot-guest"))
        self.answers = [(0, self.A), (0, "rebooting in 5 seconds"), (0, self.B)]
        with mock.patch.object(engine.time, "sleep", lambda s: None):
            self.assertEqual(engine.run_remote(rule, "moby", "")[0], "succeeded")
        self.assertEqual(engine.command_for(rule, ""), "reboot")


class DailyLimit(Sandbox):
    def test_a_fourth_run_in_a_day_is_refused(self):
        outcomes = [engine.perform(self.decision(), "t")[0] for _ in range(4)]
        self.assertEqual(outcomes, ["succeeded"] * 3 + ["refused"])
        self.assertEqual(len(self.ssh), 3)
        self.assertIn("3 times in 24 hours", engine.perform(self.decision(), "t")[1])

    def test_failures_count_too(self):
        self.code = 1
        outcomes = [engine.perform(self.decision(), "t")[0] for _ in range(4)]
        self.assertEqual(outcomes, ["failed"] * 3 + ["refused"])

    def test_it_is_per_runbook_host_and_unit(self):
        for _ in range(3):
            engine.perform(self.decision(), "t")
        self.assertEqual(engine.perform(self.decision("rerun-vpn-sync-failing"), "t")[0], "succeeded")
        # Two rules for the same runbook, host and unit share the allowance.
        for _ in range(3):
            engine.perform(self.decision("rerun-vpn-sync-late"), "t")
        self.assertEqual(engine.perform(self.decision("rerun-vpn-sync-failing"), "t")[0], "refused")

    def test_noop_is_not_limited(self):
        decision = self.decision("engine-test")
        self.assertEqual([engine.perform(decision, "t")[0] for _ in range(5)], ["succeeded"] * 5)

    def test_it_lapses_after_a_day(self):
        for _ in range(3):
            engine.perform(self.decision(), "t")
        old = time.time() + 86401
        with mock.patch.object(engine.time, "time", return_value=old):
            self.assertEqual(engine.perform(self.decision(), "t")[0], "succeeded")

    def test_it_survives_a_restart(self):
        for _ in range(3):
            engine.perform(self.decision(), "t")
        self.assertTrue(pathlib.Path(engine.RUNS).exists())
        self.assertFalse(engine.take_run("rerun-job|delphi|rpz-update.service"))

    def test_the_hourly_cooldown_is_for_alerts_only(self):
        self.assertTrue(engine.claim("k"))
        self.assertFalse(engine.claim("k"))
        self.assertTrue(engine.take_run("a|b|c"))
        self.assertTrue(engine.take_run("a|b|c"))


class SshArgv(Sandbox):
    HOSTILE = "rpz-update.service; reboot $(id) `id` \n --help -oProxyCommand=x"

    def test_the_argv_is_exact(self):
        engine.perform(self.decision(), "t")
        self.assertEqual(self.ssh[0], [
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes",
            "-o", "UserKnownHostsFile=/etc/runbook/known_hosts", "-o", "AddressFamily=inet",
            "-i", "/var/lib/runbook/.ssh/id_ed25519", "--", "runbook-run@192.168.8.51",
            "rerun-job rpz-update.service"])

    def test_alert_text_never_reaches_it(self):
        labels = {"alertname": "systemd unit failed", "instance": "delphi.home:9100", "name": self.HOSTILE}
        decision = engine.decide(RULES, labels)
        decision["rule"] = dict(decision["rule"], mode="live")
        self.assertFalse(decision["allowed"])
        engine.perform(decision, "alert x 1")
        self.assertEqual(self.ssh, [])

    def test_an_allowed_unit_comes_from_the_rule_not_the_label(self):
        labels = {"alertname": "systemd unit failed", "instance": "delphi.home:9100", "name": "rpz-update.service"}
        decision = engine.decide(RULES, labels)
        decision["rule"] = dict(decision["rule"], mode="live")
        engine.perform(decision, "t")
        self.assertEqual(self.ssh[0][-1], "restart-unit rpz-update.service")

    def test_the_commands(self):
        self.assertEqual(engine.command_for({"runbook": "free-disk"}, ""), "free-disk")
        self.assertEqual(engine.command_for({"runbook": "restart-services"}, ""), "restart-services")
        self.assertEqual(engine.command_for({"runbook": "noop"}, ""), "noop")
        self.assertEqual(engine.command_for({"runbook": "restart-unit"}, "a.service"), "restart-unit a.service")


class RunEndpoint(Sandbox):
    def request(self, **changes):
        request = {"rule": "rerun-blocklist-stale", "host": "delphi", "unit": "rpz-update.service",
                   "ticket": "42", "line": "1"}
        request.update(changes)
        return request

    def run_it(self, request):
        """Run /run's logic with a worker thread draining the queue, as the server does."""
        thread = threading.Thread(target=engine.worker, daemon=True)
        thread.start()
        return engine.run_now(RULES_LIVE, request)

    def test_shape_validation(self):
        good = self.request()
        self.assertEqual(engine.parse_run(good), good)
        for bad in (None, [], "x", {}, self.request(ticket="4a"), self.request(ticket="1" * 11),
                    self.request(ticket=42), self.request(line="3"), self.request(line=1),
                    self.request(rule=None), self.request(host=7), self.request(ticket="4\n2"),
                    self.request(ticket="-1"), self.request(line="rule\n")):
            self.assertIsNone(engine.parse_run(bad), bad)

    def test_an_empty_ticket_and_every_line_pass(self):
        for line in ("rule", "1", "2"):
            self.assertIsNotNone(engine.parse_run(self.request(ticket="", line=line)))

    def test_an_allowed_request_runs_and_names_ticket_and_line(self):
        status, body = self.run_it(self.request())
        self.assertEqual((status, body["outcome"]), (200, "succeeded"))
        self.assertEqual(body["id"], "abc123")
        self.assertIn("service desk ticket 42 line 1", self.records.read_text())

    def test_a_rule_with_one_target_may_be_named_alone(self):
        status, body = self.run_it(self.request(host="", unit=""))
        self.assertEqual(body["outcome"], "succeeded")
        self.assertEqual(self.ssh[0][-2:], ["runbook-run@192.168.8.51", "rerun-job rpz-update.service"])

    def test_an_unlisted_unit_is_refused(self):
        for unit in ("sshd.service", "rpz-update.service; id", "", "x" * 500):
            status, body = self.run_it(self.request(rule="restart-failed-unit", host="delphi", unit=unit))
            self.assertEqual((status, body["outcome"]), (200, "refused"), unit)
        self.assertEqual(self.ssh, [])

    def test_an_unlisted_host_is_refused(self):
        for host in ("pistis", "lenora", "ruby", "jennie", "../x", "delphi.home"):
            status, body = self.run_it(self.request(rule="free-disk", host=host, unit=""))
            self.assertEqual(body["outcome"], "refused", host)
        self.assertEqual(self.ssh, [])

    def test_the_unit_must_match_a_fixed_rules_unit(self):
        status, body = self.run_it(self.request(unit="nginx.service"))
        self.assertEqual(body["outcome"], "refused")

    def test_an_unknown_rule_is_refused_and_recorded_cleaned(self):
        status, body = self.run_it(self.request(rule="rm -rf /"))
        self.assertEqual((status, body["outcome"]), (200, "refused"))
        self.assertNotIn("rm -rf", self.records.read_text())

    def test_a_shadow_rule_answers_shadow(self):
        rules = [dict(r, mode="shadow") for r in RULES]
        threading.Thread(target=engine.worker, daemon=True).start()
        status, body = engine.run_now(rules, self.request())
        self.assertEqual(body["outcome"], "shadow")
        self.assertEqual(self.ssh, [])

    def test_the_limit_refuses_the_fourth(self):
        outcomes = [self.run_it(self.request())[1]["outcome"] for _ in range(4)]
        self.assertEqual(outcomes, ["succeeded"] * 3 + ["refused"])

    def test_no_log_no_run(self):
        self.log_ok.unlink()
        status, body = self.run_it(self.request())
        self.assertEqual((status, body["outcome"]), (503, "failed"))
        self.assertEqual(self.ssh, [])


RULES_LIVE = RULES


class Approval(RunEndpoint):
    """A rule in approval mode runs only under a change the engine itself reads as approved by the owner."""

    def setUp(self):
        super().setUp()
        (self.dir / "addresses").write_text("themis 192.168.8.50\ndelphi 192.168.8.51\n")
        patcher = mock.patch.object(engine, "USED", str(self.dir / "used.json"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.now = time.time()
        self.change = {"id": 31, "is_deleted": False, "status": {"id": 1, "name": "New"}, "global_validation": 3,
                       "content": "<p>Runbook: restart-core-unit on themis (dnsdist.service).</p><p>Reason: DNS answers nothing.</p>"}
        self.approvals = [self.approval()]
        self.reads, self.unreadable = [], None

        def read(change):
            self.reads.append(change)
            if self.unreadable:
                raise self.unreadable
            return self.change, [{"type": "Validation", "item": v} for v in self.approvals], {7}
        patcher = mock.patch.object(engine, "glpi_read", read)
        patcher.start()
        self.addCleanup(patcher.stop)

    def approval(self, ago=600, **changes):
        when = datetime.datetime.fromtimestamp(self.now - ago, datetime.timezone.utc).isoformat(timespec="seconds")
        return dict({"id": 9, "requested_approver_type": "User", "requested_approver_id": 7, "status": 3,
                     "approval_date": when, "approver": {"id": 7, "name": "peet"}}, **changes)

    def ask(self, **changes):
        return self.run_it(self.request(**dict({"rule": "restart-core-unit", "host": "themis", "unit": "dnsdist.service",
                                                "line": "2", "change": "31"}, **changes)))[1]

    def refused(self, why, **changes):
        body = self.ask(**changes)
        self.assertEqual(body["outcome"], "refused", body)
        self.assertIn(why, body["detail"])
        self.assertEqual(self.ssh, [])

    def test_an_approved_change_that_begins_with_the_run_runs_it_once(self):
        body = self.ask()
        self.assertEqual(body["outcome"], "succeeded")
        self.assertEqual(self.ssh[0][-2:], ["runbook-run@192.168.8.50", "restart-unit dnsdist.service"])
        self.assertIn("service desk ticket 42 line 2 change 31", self.records.read_text())
        self.assertEqual(self.reads, ["31"])
        body = self.ask()                                         # the same change again
        self.assertEqual((body["outcome"], len(self.ssh)), ("refused", 1))
        self.assertIn("has already been used", body["detail"])

    def test_a_failed_run_has_used_its_approval_too(self):
        self.code = 1
        self.assertEqual(self.ask()["outcome"], "failed")
        self.code = 0
        self.assertEqual((self.ask()["outcome"], len(self.ssh)), ("refused", 1))

    def test_no_change_no_run(self):
        self.refused("none was named", change="")
        body = self.run_it({k: v for k, v in self.request(rule="restart-core-unit", host="themis", unit="dnsdist.service").items()})[1]
        self.assertEqual((body["outcome"], self.ssh, self.reads), ("refused", [], []))

    def test_the_change_must_begin_with_exactly_this_run(self):
        for content in ("<p>Runbook: restart-core-unit on delphi (pdns-recursor.service).</p>",
                        "<p>Runbook: restart-core-unit on themis (dnsdist.service)</p><p>no full stop</p>",
                        "<p>Runbook: restart-core-unit on themis.</p>",
                        "<p>Runbook: free-disk on themis (dnsdist.service).</p>",
                        "<p>Please read this.</p><p>Runbook: restart-core-unit on themis (dnsdist.service).</p>",
                        "<p>Pull request: https://git.example/peet/homelab/pulls/1</p>", "", None):
            with self.subTest(content=content):
                self.change["content"] = content
                self.refused("does not begin with this run")

    def test_the_line_reads_the_same_however_glpi_kept_the_markup(self):
        self.change["content"] = "&lt;p&gt;Runbook: restart-core-unit on themis (dnsdist.service).&lt;/p&gt;&lt;p&gt;Reason&lt;/p&gt;"
        self.assertEqual(self.ask()["outcome"], "succeeded")

    def test_only_the_owners_own_approval_counts(self):
        cases = {"is not approved": [self.approval(status=2)],
                 "is not approved ": [self.approval(), self.approval(id=10, status=4)],
                 "is not approved  ": [],
                 "asked of the owner and given by them": [self.approval(requested_approver_type="Group", requested_approver_id=3)],
                 "asked of the owner and given by them ": [self.approval(requested_approver_id=9, approver={"id": 9, "name": "service-desk"})],
                 "asked of the owner and given by them  ": [self.approval(approver={"id": 9, "name": "service-desk"})],
                 "more than a day old": [self.approval(ago=90000)],
                 "more than a day old ": [self.approval(approval_date=None)]}
        for why, approvals in cases.items():
            with self.subTest(why=why, approvals=approvals):
                self.approvals = approvals
                self.refused(why.strip())
        self.approvals = [self.approval()]
        self.change["global_validation"] = 2                      # GLPI's own verdict must agree
        self.refused("is not approved")

    def test_a_change_that_has_ended_runs_nothing(self):
        for status in (5, 6, 8, 13, 14):
            self.change["status"] = {"id": status}
            self.refused("is not open")
        self.change.update(status={"id": 1}, is_deleted=True)
        self.refused("is not open")

    def test_glpi_unread_is_a_refusal(self):
        gone = lambda code: engine.urllib.error.HTTPError("https://itsm.example", code, "x", {}, None)
        for error in (OSError("down"), ValueError("not JSON"), KeyError("url"), TypeError("x"), gone(500), gone(401)):
            self.unreadable = error
            self.refused("could not be read from GLPI")
        self.unreadable = gone(404)
        self.refused("change 31 is not there")

    def test_the_target_must_still_be_on_the_rules_list(self):
        self.change["content"] = "<p>Runbook: restart-core-unit on themis (sshd.service).</p>"
        body = self.ask(unit="sshd.service")
        self.assertEqual((body["outcome"], self.ssh, self.reads), ("refused", [], []))

    def test_the_daily_limit_holds_under_an_approval(self):
        for number in ("31", "32", "33"):
            self.assertEqual(self.ask(change=number)["outcome"], "succeeded")
        body = self.ask(change="34")
        self.assertIn("already run 3 times", body["detail"])
        self.assertNotIn("34", json.loads((self.dir / "used.json").read_text()))   # refused by the limit: the approval is not spent

    def test_an_alert_never_matches_it(self):
        self.assertIsNone(engine.decide(RULES, {"alertname": "", "instance": "themis.home:9100", "name": "dnsdist.service"}))
        self.assertEqual(engine.accept(RULES, [{"status": "firing", "fingerprint": "ab", "labels": {
            "alertname": "restart-core-unit", "instance": "themis.home:9100", "name": "dnsdist.service"}}]), 0)

    def test_the_change_number_is_digits(self):
        for bad in ("31; id", "x", "1" * 11, 31, None, "-1"):
            self.assertIsNone(engine.parse_run(self.request(change=bad)), bad)
        self.assertIsNotNone(engine.parse_run(self.request(change="")))

    def test_a_live_rule_takes_no_notice_of_a_change(self):
        body = self.run_it(self.request(change="31"))[1]
        self.assertEqual((body["outcome"], self.reads), ("succeeded", []))


class ReadingGlpi(unittest.TestCase):
    """The engine's own read of a change and its approvals, against a local server."""

    def test_it_logs_in_and_reads_both(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        seen = []

        class Glpi(BaseHTTPRequestHandler):
            def answer(self):
                size = int(self.headers.get("Content-Length") or 0)
                seen.append((self.command, self.path, self.rfile.read(size).decode(), self.headers.get("Authorization")))
                body = {"/token": {"access_token": "tok"}, "/Assistance/Change/31": {"id": 31},
                        "/Assistance/Change/31/Timeline/Validation": [{"item": {"id": 9}}]}.get(self.path)
                data = json.dumps(body).encode()
                self.send_response(200 if body is not None else 404)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = answer

            def log_message(self, *args):
                pass
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Glpi)
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        with tempfile.TemporaryDirectory() as directory:
            pathlib.Path(directory, "glpi.json").write_text(json.dumps({
                "url": f"http://127.0.0.1:{httpd.server_address[1]}", "client_id": "c", "client_secret": "s",
                "username": "service-desk", "password": "p", "users": {"peet": 7}}))
            with mock.patch.dict(engine.os.environ, {"CREDENTIALS_DIRECTORY": directory}):
                self.assertEqual(engine.glpi_read("31"), ({"id": 31}, [{"item": {"id": 9}}], {7}))
            with mock.patch.dict(engine.os.environ, {"CREDENTIALS_DIRECTORY": directory + "/none"}):
                with self.assertRaises(OSError):
                    engine.glpi_read("31")
        self.assertIn("grant_type=password", seen[0][2])
        self.assertEqual([(s[0], s[1], s[3]) for s in seen[1:]], [("GET", "/Assistance/Change/31", "Bearer tok"),
                                                                 ("GET", "/Assistance/Change/31/Timeline/Validation", "Bearer tok")])


class Describe(unittest.TestCase):
    def test_every_rule_is_described(self):
        for rule in RULES:
            info = engine.describe(rule)
            plan = {"impact", "backout", "checks"} if rule["mode"] == "approval" else set()
            self.assertEqual(set(info), {"name", "alert", "runbook", "mode", "description", "hosts", "units"} | plan)
            json.dumps(info)

    def test_hosts_and_units(self):
        info = engine.describe(next(r for r in RULES if r["name"] == "rerun-blocklist-stale"))
        self.assertEqual((info["hosts"], info["units"]), (["delphi"], {"delphi": ["rpz-update.service"]}))
        info = engine.describe(next(r for r in RULES if r["name"] == "free-disk"))
        self.assertIn("themis", info["hosts"])
        self.assertEqual(info["units"], {})


if __name__ == "__main__":
    unittest.main()
