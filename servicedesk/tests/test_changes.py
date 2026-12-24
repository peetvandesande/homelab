"""Patch windows: a host opens a standard change, its alerts are paused, and it closes the change.

Run: python3 -m unittest discover -s servicedesk/tests
The clock is moved by hand, and the Grafana, Prometheus and GLPI peers are the fakes in fakes.py.
"""
import hashlib
import json
import pathlib
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from fakes import PATCH_KEY, World, sd

MINUTE, HOUR, DAY = 60, 3600, 86400
REAL_SERVICES = sd.load_json(str(pathlib.Path(__file__).resolve().parents[2] / "glpi/services.json"))["services"]
LINE3 = 3   # CRED's group id for line 3 in fakes.py


def token(host, key=PATCH_KEY):
    return hashlib.sha256(f"{key}:{host}".encode()).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.gf, self.pm, self.g = self.w.grafana, self.w.prometheus, self.w.glpi

    @property
    def d(self):
        return self.w.desk

    def open(self, host="moby", reboot=False, reason="Routine security updates", packages=("openssl",)):
        return self.d.open_change({"host": host, "packages": list(packages), "reboot_allowed": reboot, "reason": reason})

    def opened(self, host="moby", **kwargs):
        code, body = self.open(host, **kwargs)
        self.assertEqual(code, 200, body)
        return body["change"]

    def close(self, change, host="moby", outcome="succeeded", detail="All checks passed."):
        return self.d.close_change({"host": host, "change": change, "outcome": outcome, "detail": detail})

    def set_up(self, instance, value):
        """Make every series of one instance read `value`, as a host that has gone down (or come back) reads."""
        self.pm.series = [(labels, value if labels.get("instance") == instance else v) for labels, v in self.pm.series]

    def settled(self):
        """Past the time the desk waits before it believes what Prometheus shows."""
        self.w.clock.advance(sd.CLOSE_SETTLE + 1)
        self.d.tick()

    def texts(self, change):
        return " | ".join(f["content"] for f in self.g.changes[change]["followups"])


class Opening(Base):
    def test_a_window_pauses_the_host_and_opens_a_standard_change(self):
        now = self.w.clock()
        change = self.opened("moby")
        record = self.g.changes[change]
        self.assertEqual(record["name"], "Security patching – moby")
        self.assertEqual((record["status"]["id"], record["category"]), (11, 15))
        # one silence per label, for moby's own labels and its one service of probes
        self.assertEqual(len(self.gf.silences), 7)
        instance = [s for s in self.gf.silences.values() if s["matchers"][0]["name"] == "instance"]
        self.assertEqual(instance[0]["matchers"][0], {"name": "instance", "value": r"moby\.home(:.*)?", "isRegex": True, "isEqual": True})
        self.assertEqual(instance[0]["createdBy"], "service-desk")

    def test_a_reboot_window_is_half_an_hour_and_a_plain_one_fifteen_minutes(self):
        now = self.w.clock()
        self.assertEqual(self.open("moby", reboot=True)[1]["until"], int(now) + 1800)
        self.close(next(iter(self.g.changes)), outcome="failed")   # the first window must end before the next opens
        self.w.clock.advance(13 * HOUR)
        self.assertEqual(self.open("themis", reboot=False)[1]["until"], int(now) + 13 * HOUR + 900)

    def test_text_from_the_host_is_escaped_in_the_description(self):
        change = self.opened(reason="<script>x</script> & y", packages=["a<b"])
        content = self.g.changes[change]["content"]
        self.assertIn("&lt;script&gt;x&lt;/script&gt; &amp; y", content)
        self.assertIn("a&lt;b", content)
        self.assertNotIn("<script>", content)
        self.assertIn("Service: Security patching<br>Host: moby", content)

    def test_a_malformed_request_is_400(self):
        self.assertEqual(self.d.open_change({"host": "moby"})[0], 400)
        self.assertEqual(self.d.open_change({"host": "moby", "packages": [1], "reboot_allowed": False, "reason": ""})[0], 400)
        self.assertEqual(self.d.open_change({"host": "moby", "packages": [], "reboot_allowed": 1, "reason": ""})[0], 400)
        self.assertEqual(self.g.changes, {})

    def test_no_grafana_token_refuses_before_anything_is_made(self):
        self.d.grafana.token = ""
        self.assertEqual(self.open()[0], 503)
        self.assertEqual((self.g.changes, self.gf.silences), ({}, {}))

    def test_no_change_category_is_a_503_that_says_why(self):
        self.d.cfg["glpi"].pop("change_category")
        code, body = self.open()
        self.assertEqual(code, 503)
        self.assertIn("change category", body["reason"])
        self.assertEqual((self.g.changes, self.gf.silences), ({}, {}))

    def test_prometheus_down_is_a_503_with_nothing_made(self):
        self.pm.down = True
        self.assertEqual(self.open()[0], 503)
        self.assertEqual((self.g.changes, self.gf.silences), ({}, {}))

    def test_glpi_refusing_or_down_is_a_503_with_nothing_paused(self):
        self.g.refuse_change = True
        self.assertEqual(self.open()[0], 503)
        self.g.refuse_change = False
        self.g.down = True
        self.assertEqual(self.open()[0], 503)
        self.g.down = False
        self.assertEqual(self.gf.silences, {})

    def test_grafana_refusing_a_silence_cancels_the_change_and_lifts_what_was_made(self):
        self.gf.refuse_after = 1   # the first silence is made, the second refused
        code, body = self.open()
        self.assertEqual(code, 503)
        self.assertIn("Grafana", body["reason"])
        self.assertEqual(self.gf.silences, {})   # the one that was made is deleted at once
        self.w.run()   # the cancellation reaches GLPI
        (gid,) = self.g.changes
        self.assertEqual(self.g.changes[gid]["status"]["id"], 14)
        self.assertIn("No window was opened", self.texts(gid))
        self.assertEqual(self.close(gid)[0], 404)   # a cancelled change is not one the host can close

    def test_grafana_down_is_a_cancellation_that_reaches_glpi_later(self):
        self.gf.down = True
        self.assertEqual(self.open()[0], 503)
        self.w.run()
        (gid,) = self.g.changes
        self.assertEqual(self.g.changes[gid]["status"]["id"], 14)   # GLPI was down too, so this was the next tick's work


class Plans(Base):
    """The plan goes to GLPI's own fields, which only its classic API can write."""

    def classic(self, token="app"):
        self.d.classic = sd.Classic(dict(self.d.cfg["glpi"], classic_url=self.g.url + "/v1", classic_app_token=token))

    def unwritten(self):
        row = self.d.one("select value from counters where name = 'change_plans_unwritten_total'")
        return row["value"] if row else 0

    def test_the_plan_moves_out_of_the_description_into_glpis_own_fields(self):
        self.classic()
        record = self.g.changes[self.opened("moby", reboot=True)]
        self.assertIn("<b>Reason:</b> Routine security updates", record["content"])
        self.assertIn("<b>Packages:</b> openssl", record["content"])
        self.assertIn("Service: Security patching<br>Host: moby", record["content"])
        for label in ("Risk", "Rollout", "Backout", "Checks"):
            self.assertNotIn(f"{label}:", record["content"])
        self.assertIn("The host may reboot.", record["impactcontent"])
        self.assertIn("Alerts for moby are paused while the window is open.", record["impactcontent"])
        self.assertIn("One host at a time", record["rolloutplancontent"])
        self.assertIn("Restore from last night's backup.", record["backoutplancontent"])
        self.assertIn("Boot finished, no newly failed units", record["checklistcontent"])
        self.assertEqual((record["status"]["id"], record["category"]), (11, 15))   # what the first write set is left alone
        self.assertEqual((len(self.g.to("/v1/Change/500")), self.g.sessions, self.unwritten()), (1, 0, 0))

    def test_text_from_the_host_is_escaped_where_it_moves_to(self):
        self.classic()
        record = self.g.changes[self.opened("<b>moby", reason="<script>x</script>")]
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", record["content"])
        self.assertIn("Alerts for &lt;b&gt;moby are paused", record["impactcontent"])

    def test_without_a_classic_api_the_plan_stays_in_the_description(self):
        record = self.g.changes[self.opened()]
        self.assertIn("<b>Rollout:</b> One host at a time", record["content"])
        self.assertNotIn("rolloutplancontent", record)
        self.assertEqual([c for c in self.g.calls if c[1].startswith("/v1/")], [])

    def test_a_plan_glpi_will_not_take_stays_in_the_description_and_the_window_opens(self):
        for refusal in ("update", "token", "down"):
            with self.subTest(refusal=refusal):
                self.classic("wrong" if refusal == "token" else "app")
                self.g.classic_reply = (400, ["ERROR_GLPI_UPDATE", "no"]) if refusal == "update" else None
                if refusal == "down":
                    self.d.classic.url = "http://127.0.0.1:1/v1"   # nothing listens there
                before = self.unwritten()
                change = self.opened("moby")
                record = self.g.changes[change]
                self.assertIn("<b>Rollout:</b> One host at a time", record["content"])
                self.assertIn("<b>Backout:</b>", record["content"])
                self.assertNotIn("rolloutplancontent", record)
                self.assertEqual((self.unwritten(), self.g.sessions), (before + 1, 0))   # counted, and no session left open
                self.assertEqual(len(self.gf.silences), 7)   # the host is paused all the same
                self.close(change, outcome="failed")          # so that the next one may open
                self.w.clock.advance(13 * HOUR)
                self.gf.silences.clear()

    def test_the_metric_says_how_many_plans_stayed_behind(self):
        self.d.write_metrics()
        self.assertIn("service_desk_change_plans_unwritten_total 0", open(self.d.cfg["prom"]).read())


class Limits(Base):
    def test_another_window_open_is_a_409_that_can_be_retried(self):
        self.opened("moby")
        self.assertEqual(self.open("themis"), (409, {"reason": "another host's window is still open", "retry": True}))

    def test_a_window_that_is_verifying_still_blocks_the_next_host(self):
        change = self.opened("moby")
        self.close(change)
        self.set_up("moby.home:9100", "0")   # monitoring has not recovered yet
        self.d.tick()
        self.assertEqual(self.open("themis")[0], 409)

    def test_a_failed_window_stops_every_host_for_twelve_hours(self):
        change = self.opened("moby")
        self.close(change, outcome="failed")
        code, body = self.open("themis")
        self.assertEqual((code, body["retry"]), (409, False))
        self.w.clock.advance(12 * HOUR - MINUTE)
        self.assertEqual(self.open("themis")[0], 409)
        self.w.clock.advance(2 * MINUTE)
        self.assertEqual(self.open("themis")[0], 200)

    def test_an_expired_window_stops_every_host_for_twelve_hours_too(self):
        self.opened("moby")
        self.w.clock.advance(16 * MINUTE)
        self.d.tick()
        self.assertEqual(self.open("themis"), (409, {"reason": "a window failed in the last 12 hours, so nothing opens until then",
                                                     "retry": False}))

    def test_a_host_may_open_two_windows_a_day_and_no_more(self):
        for _ in range(2):
            change = self.opened("moby")
            self.close(change)
            self.settled()
            self.w.clock.advance(MINUTE)
        code, body = self.open("moby")
        self.assertEqual(code, 429)
        self.assertIn("moby", body["reason"])
        self.w.clock.advance(DAY + HOUR)
        self.assertEqual(self.open("moby")[0], 200)


class Closing(Base):
    def test_a_succeeded_close_waits_for_monitoring_and_then_resumes(self):
        change = self.opened("moby")
        self.set_up("moby.home:9100", "0")   # the host is still down when it reports back
        self.assertEqual(self.close(change), (200, {"state": "verifying"}))
        self.settled()
        self.assertEqual(len(self.gf.silences), 7)   # still paused while it waits
        self.assertNotEqual(self.g.changes[change]["status"]["id"], 6)
        self.set_up("moby.home:9100", "1")
        self.d.tick()
        self.assertEqual(self.gf.silences, {})
        self.assertEqual(self.g.changes[change]["status"]["id"], 6)
        self.assertTrue(self.g.changes[change]["solutions"])
        self.assertIn("live again", self.texts(change))

    def test_monitoring_is_not_believed_until_it_has_had_time_to_scrape(self):
        change = self.opened("moby")
        self.close(change)
        self.d.tick()   # every series reads 1, but from before the install
        self.assertEqual(len(self.gf.silences), 7)
        self.assertEqual(self.close(change), (200, {"state": "verifying"}))
        self.settled()
        self.assertEqual(self.close(change), (200, {"state": "closed"}))

    def test_a_close_that_never_recovers_fails_after_the_deadline_and_names_what_is_down(self):
        change = self.opened("moby")
        self.set_up("moby.home:9100", "0")
        self.close(change)
        self.w.clock.advance(9 * MINUTE)
        self.d.tick()
        self.assertEqual(self.d.one("select state from changes where glpi_id = ?", change)["state"], "verifying")
        self.w.clock.advance(6 * MINUTE)   # past the close plus ten minutes, and past the window's end
        self.d.tick()
        self.assertEqual(self.d.one("select state from changes where glpi_id = ?", change)["state"], "review")
        self.assertEqual(self.g.changes[change]["status"]["id"], 8)
        self.assertIn("instance=moby.home:9100", self.texts(change))
        self.assertEqual(self.gf.silences, {})

    def test_a_failed_close_lifts_the_pause_at_once_and_goes_to_review(self):
        change = self.opened("moby")
        self.assertEqual(self.close(change, outcome="failed", detail="apt broke"), (200, {"state": "review"}))
        self.assertEqual(self.gf.silences, {})
        self.d.tick()
        self.assertEqual(self.g.changes[change]["status"]["id"], 8)
        self.assertIn(("Group", LINE3), [(m["type"], m["id"]) for m in self.g.changes[change]["team"]])
        self.assertIn("The patch failed: apt broke", self.texts(change))

    def test_a_window_with_no_close_expires_lifts_the_pause_and_goes_to_review(self):
        change = self.opened("moby")
        self.w.clock.advance(15 * MINUTE + 1)
        self.d.tick()
        self.assertEqual(self.gf.silences, {})
        self.assertEqual(self.g.changes[change]["status"]["id"], 8)
        self.assertIn("went silent", self.texts(change))
        self.assertIn(("Group", LINE3), [(m["type"], m["id"]) for m in self.g.changes[change]["team"]])
        self.assertEqual(self.d.one("select state from changes where glpi_id = ?", change)["state"], "expired")

    def test_a_late_close_adds_a_followup_and_stays_in_review(self):
        change = self.opened("moby")
        self.w.clock.advance(20 * MINUTE)
        self.assertEqual(self.close(change), (200, {"state": "review"}))
        self.assertEqual(self.close(change), (200, {"state": "review"}))   # repeated: no second followup
        self.d.tick()
        self.assertEqual(self.texts(change).count("Closed late"), 1)
        self.assertEqual(self.g.changes[change]["status"]["id"], 8)

    def test_a_repeated_close_returns_the_current_state_and_changes_nothing(self):
        change = self.opened("moby")
        self.assertEqual(self.close(change), (200, {"state": "verifying"}))
        self.assertEqual(self.close(change), (200, {"state": "verifying"}))
        self.settled()
        before = self.texts(change)
        self.assertEqual(self.close(change), (200, {"state": "closed"}))
        self.d.tick()
        self.assertEqual(self.texts(change), before)
        self.assertEqual(self.texts(change).count("Result: succeeded"), 1)

    def test_a_close_for_another_hosts_change_is_a_404(self):
        change = self.opened("moby")
        self.assertEqual(self.close(change, host="themis")[0], 404)
        self.assertEqual(self.close(change, outcome="maybe")[0], 400)

    def test_glpi_down_at_close_time_is_retried_from_tick(self):
        change = self.opened("moby")
        self.g.down = True
        self.assertEqual(self.close(change), (200, {"state": "verifying"}))
        self.d.tick()
        self.g.down = False
        self.d.tick()
        self.assertIn("Result: succeeded", self.texts(change))

    def test_grafana_down_when_lifting_is_retried_until_it_returns(self):
        change = self.opened("moby")
        self.gf.down = True
        self.assertEqual(self.close(change, outcome="failed"), (200, {"state": "review"}))
        self.assertEqual(len(self.d.one("select silences from changes where glpi_id = ?", change)["silences"]) > 2, True)
        self.gf.down = False
        self.d.tick()
        self.assertEqual(self.gf.silences, {})

    def test_a_restart_in_the_middle_of_a_window_carries_on(self):
        change = self.opened("moby")
        self.w.desk = self.w.new_desk()   # as if the service had restarted
        self.assertEqual(len(self.gf.silences), 7)
        self.assertEqual(self.close(change), (200, {"state": "verifying"}))
        self.settled()
        self.assertEqual(self.gf.silences, {})
        self.assertEqual(self.g.changes[change]["status"]["id"], 6)

    def test_a_note_is_a_followup_for_its_own_host_only(self):
        change = self.opened("moby")
        self.assertEqual(self.d.note_change({"host": "moby", "change": change, "text": "<b>checked</b> the unit"}), (200, {}))
        self.assertEqual(self.d.note_change({"host": "themis", "change": change, "text": "x"})[0], 404)
        self.d.tick()
        self.assertIn("&lt;b&gt;checked&lt;/b&gt; the unit", self.texts(change))

    def test_metrics_count_windows_by_outcome_and_the_open_ones(self):
        change = self.opened("moby")
        self.close(change)
        self.settled()
        self.d.write_metrics()
        text = open(self.d.cfg["prom"]).read()
        self.assertIn('service_desk_changes_total{outcome="succeeded"} 1', text)
        self.assertIn("service_desk_change_windows_open 0", text)


class Silences(Base):
    """What each host's window pauses, against the real services.json."""

    def setUp(self):
        super().setUp()
        self.d.services = REAL_SERVICES

    def test_every_silence_excludes_the_heartbeat(self):
        for host in sorted(self.d.host_names):
            for group in self.d.silence_groups(host):
                heartbeat = [m for m in group if m["name"] == "heartbeat"]
                self.assertEqual(heartbeat, [{"name": "heartbeat", "value": "true", "isRegex": False, "isEqual": False}], host)

    def test_lenora_is_one_silence_over_every_alert(self):
        groups = self.d.silence_groups("lenora")
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0][0], {"name": "alertname", "value": ".+", "isRegex": True, "isEqual": True})

    def test_a_host_is_matched_on_its_own_labels_and_its_services_probes(self):
        matchers = self.d.matchers_for("moby")
        self.assertEqual([name for name, _, _ in matchers], ["instance", "role", "subject", "vantage", "peer", "host", "service"])
        service = matchers[-1][1]
        self.assertTrue(self.d.covered("moby", {"job": "blackbox", "service": "n8n-webhook", "role": "prometheus"}))
        self.assertFalse(self.d.covered("themis", {"job": "blackbox", "service": "n8n-webhook", "role": "prometheus"}))
        self.assertIn("n8n", service)

    def test_prometheus_has_no_role_silence_because_every_probe_carries_that_role(self):
        names = [name for name, _, _ in self.d.matchers_for("prometheus")]
        self.assertIn("instance", names)
        self.assertNotIn("role", names)
        self.assertFalse(self.d.covered("prometheus", {"job": "blackbox", "kind": "http", "role": "prometheus"}))

    def test_lab_wide_dns_probes_stay_live_while_a_dns_server_is_patched(self):
        probe = {"job": "blackbox", "kind": "dns", "check": "dns", "service": "internal", "role": "prometheus",
                 "instance": "internal.home"}
        self.assertFalse(self.d.covered("themis", probe))
        self.assertFalse(self.d.covered("pythia", probe))
        self.assertNotIn("service", [name for name, _, _ in self.d.matchers_for("themis")])

    def test_a_tunnel_probe_is_silenced_for_its_peer_only(self):
        probe = {"job": "blackbox", "kind": "tunnel", "peer": "ruby", "role": "prometheus", "instance": "192.168.204.254"}
        self.assertTrue(self.d.covered("ruby", probe))
        self.assertFalse(self.d.covered("jennie", probe))

    def test_tls_probes_are_left_out_of_every_host_but_lenora(self):
        probe = {"job": "blackbox", "kind": "tls", "role": "prometheus", "instance": "192.168.8.50:443"}
        self.assertFalse(self.d.covered("themis", probe))
        self.assertTrue(self.d.covered("lenora", probe))

    def test_the_baseline_is_the_hosts_own_series_that_were_up(self):
        self.assertEqual([labels["instance"] for labels in self.d.baseline("themis")], ["themis.home:9100"])
        self.assertEqual(len(self.d.baseline("lenora")), len(self.pm.series))


class Http(Base):
    """The real handler: a host's own token opens windows for that host, and nothing else gets in."""

    def setUp(self):
        super().setUp()
        sd.Handler.desk, sd.Handler.workers, sd.Handler.token = self.d, None, b"secret"
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), sd.Handler)
        threading.Thread(target=lambda: self.httpd.serve_forever(poll_interval=0.01), daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, path, body, bearer):
        request = urllib.request.Request(self.base + path, method="POST", data=json.dumps(body).encode(),
                                         headers={"Authorization": f"Bearer {bearer}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request) as reply:
                return reply.status, json.loads(reply.read() or b"null")
        except urllib.error.HTTPError as error:
            payload = error.read()
            error.close()
            return error.code, json.loads(payload) if payload else None

    def open_body(self, host="moby"):
        return {"host": host, "packages": ["openssl"], "reboot_allowed": False, "reason": "Routine"}

    def test_a_host_opens_a_window_with_its_own_token(self):
        status, body = self.call("/change/open", self.open_body("moby"), token("moby"))
        self.assertEqual(status, 200)
        self.assertIn("change", body)

    def test_a_host_cannot_open_for_another_host(self):
        self.assertEqual(self.call("/change/open", self.open_body("moby"), token("themis"))[0], 401)
        self.assertEqual(self.call("/change/open", self.open_body("moby"), token("moby", key="another"))[0], 401)
        self.assertEqual(self.g.changes, {})

    def test_desk_token_does_not_open_windows(self):
        self.assertEqual(self.call("/change/open", self.open_body("moby"), "secret")[0], 401)

    def test_an_unknown_host_is_refused(self):
        self.assertEqual(self.call("/change/open", self.open_body("nowhere"), token("nowhere"))[0], 401)

    def test_an_empty_patch_key_refuses_every_change_call(self):
        self.d.patch_key = ""
        self.assertEqual(self.call("/change/open", self.open_body("moby"), token("moby"))[0], 401)

    def test_patch_tokens_do_not_work_on_alert(self):
        self.assertEqual(self.call("/alert", {"alerts": []}, token("moby"))[0], 401)

    def test_a_malformed_body_is_400(self):
        request = urllib.request.Request(self.base + "/change/open", method="POST", data=b"{not json",
                                         headers={"Authorization": f"Bearer {token('moby')}"})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request)
        self.assertEqual(caught.exception.code, 400)

    def test_a_second_window_gets_409_and_the_whole_cycle_works_over_http(self):
        status, body = self.call("/change/open", self.open_body("moby"), token("moby"))
        change = body["change"]
        self.assertEqual(self.call("/change/open", self.open_body("themis"), token("themis"))[0], 409)
        self.assertEqual(self.call("/change/note", {"host": "moby", "change": change, "text": "started"}, token("moby"))[0], 200)
        self.assertEqual(self.call("/change/close", {"host": "moby", "change": change, "outcome": "succeeded", "detail": ""},
                                   token("moby")), (200, {"state": "verifying"}))


if __name__ == "__main__":
    unittest.main()
