"""Tests for the weekly report. Run: python3 -m unittest discover -s estate-report/tests"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import re
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "lexie/usr/local/bin/estate-weekly"
loader = importlib.machinery.SourceFileLoader("weekly", str(SCRIPT))
spec = importlib.util.spec_from_loader("weekly", loader)
weekly = importlib.util.module_from_spec(spec)
loader.exec_module(weekly)


def ann(t, state, name, rule=1, **labels):
    text = ", ".join([f"alertname={name}"] + [f"{k}={v}" for k, v in labels.items()])
    return {"time": t * 1000, "newState": state, "alertName": name, "alertId": rule,
            "text": f"{name} {{{text}}} - A=1.000000"}


class Incidents(unittest.TestCase):
    def test_fired_and_resolved(self):
        eps = weekly.incidents([ann(100, "Pending", "Disk low", instance="moby"),
                                ann(160, "Alerting", "Disk low", instance="moby"),
                                ann(760, "Normal", "Disk low", instance="moby")], until=1000)
        (e,) = eps.values()
        self.assertEqual((e["fired"], e["seconds"], e["open"]), (1, 600, False))

    def test_still_firing_at_the_end(self):
        (e,) = weekly.incidents([ann(100, "Alerting", "Disk low")], until=400).values()
        self.assertEqual((e["seconds"], e["open"]), (300, True))

    def test_two_hosts_are_two_rows(self):
        eps = weekly.incidents([ann(1, "Alerting", "Disk low", instance="a"),
                                ann(1, "Alerting", "Disk low", instance="b")], until=10)
        self.assertEqual(len(eps), 2)

    def test_a_rule_renamed_mid_episode_resolves(self):
        eps = weekly.incidents([ann(100, "Alerting", "Old name", rule=7),
                                ann(200, "Normal (MissingSeries)", "New name", rule=7)], until=1000)
        (e,) = eps.values()
        self.assertEqual((e["alert"], e["seconds"], e["open"]), ("New name", 100, False))

    def test_heartbeat_and_pending_only_are_left_out(self):
        eps = weekly.incidents([ann(1, "Alerting", "Heartbeat"),
                                ann(1, "Pending", "Disk low"), ann(2, "Normal", "Disk low")], until=10)
        self.assertEqual(eps, {})


class Verdict(unittest.TestCase):
    def tearDown(self):
        weekly.issues.clear()

    def test_checks_decide(self):
        weekly.issue("something")
        self.assertEqual(weekly.verdict_line("smooth sailing"), "needs attention (1)")

    def test_the_subject_counts_what_is_under_investigation(self):
        weekly.issue("a")
        weekly.issue("b")
        weekly.issues[0]["status"] = "with the service desk"
        self.assertEqual(weekly.verdict_line(None), "needs attention (2, 1 with the service desk)")

    def test_claude_can_only_add_concern(self):
        self.assertEqual(weekly.verdict_line("needs attention"), "needs attention (Claude)")
        self.assertEqual(weekly.verdict_line("smooth sailing"), "smooth sailing")
        self.assertEqual(weekly.verdict_line(None), "smooth sailing")


class Schedule(unittest.TestCase):
    def test_sally_is_judged_by_its_hours(self):
        self.assertEqual(weekly.scheduled_jobs(), {"sally": 5.0})
        self.assertFalse(weekly.over_schedule(0, 5))     # off all day: the backup alerts say so
        self.assertFalse(weekly.over_schedule(6.5, 5))   # a long night
        self.assertTrue(weekly.over_schedule(7.5, 5))    # did not power off


class FollowUp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.saved = dict(weekly.CONF)
        weekly.CONF.update(STATE=os.path.join(self.dir.name, "s", "state.json"), DESK_URL="desk")
        self.posted = []
        self.real = weekly.post_alert
        self.reply = 1

        def fake(url, token, alert):
            if self.reply is None:
                raise OSError("down")
            self.posted.append((url, alert))
            return self.reply
        weekly.post_alert = fake

    def tearDown(self):
        weekly.post_alert = self.real
        weekly.CONF.clear()
        weekly.CONF.update(self.saved)
        weekly.issues.clear()
        self.dir.cleanup()

    def items(self, *texts, section=None, **kw):
        """Issues each in its own section, or all in `section`."""
        weekly.issues.clear()
        for n, t in enumerate(texts):
            weekly.section = section or f"s{n}"
            weekly.issue(t, **kw)
        return list(weekly.issues)

    def test_keys_survive_changing_numbers(self):
        self.assertEqual(weekly.issue_key("moby: root filesystem 91% full"),
                         weekly.issue_key("moby: root filesystem 87% full"))
        self.assertNotEqual(weekly.issue_key("moby: root filesystem 91% full"),
                            weekly.issue_key("loki: root filesystem 91% full"))
        self.assertEqual(weekly.issue_key("scrape job n8n: up 94.7% of the week"),
                         "scrape job n8n: up N% of the week")

    def test_every_issue_becomes_a_ticket_however_many_there_are(self):
        texts = [f"problem {chr(97 + n)}" for n in range(12)]
        items = weekly.follow_up(self.items(*texts), now=1000)
        self.assertEqual([i["status"] for i in items], ["with the service desk"] * 12)
        self.assertEqual([a["annotations"]["summary"] for _, a in self.posted], texts)
        self.assertEqual(len({a["fingerprint"] for _, a in self.posted}), 12)

    def test_each_issue_of_a_section_is_its_own_ticket(self):
        items = weekly.follow_up(self.items("lenora: reboot required", "metis: reboot required", section="hosts"), now=1000)
        self.assertEqual([i["status"] for i in items], ["with the service desk"] * 2)
        first, second = (a for _, a in self.posted)
        self.assertEqual((first["annotations"]["summary"], second["annotations"]["summary"]),
                         ("lenora: reboot required", "metis: reboot required"))
        self.assertEqual((first["labels"]["key"], second["labels"]["key"]),
                         ("hosts: lenora: reboot required", "hosts: metis: reboot required"))
        self.assertNotEqual(first["fingerprint"], second["fingerprint"])

    def test_each_issue_goes_to_the_desk_as_a_weekly_report_alert_naming_its_host_and_rule(self):
        (i,) = weekly.follow_up(self.items("moby: root filesystem 91% full", alert="Root filesystem nearly full",
                                           labels={"instance": "moby.home:9100", "alertname": "x", "severity": "critical"}), now=1000)
        self.assertEqual(i["status"], "with the service desk")
        (url, alert), = self.posted
        self.assertEqual(url, "desk")
        self.assertEqual(alert["labels"], {"alertname": "Weekly report", "key": f"s0: {i['key']}", "severity": "warning",
                                           "instance": "moby.home:9100", "rule": "Root filesystem nearly full"})
        self.assertEqual(alert["fingerprint"], weekly.fingerprint(i["key"]))

    def test_an_issue_with_no_rule_carries_only_its_key(self):
        weekly.follow_up(self.items("a"), now=1000)
        self.assertEqual(self.posted[0][1]["labels"], {"alertname": "Weekly report", "key": "s0: a", "severity": "warning"})

    def test_one_sent_recently_is_not_sent_again(self):
        weekly.follow_up(self.items("a"), now=1000)
        (i,) = weekly.follow_up(self.items("a"), now=1000 + 3600)
        self.assertTrue(i["status"].startswith("with the service desk since"))
        (i,) = weekly.follow_up(self.items("a"), now=1000 + 86400)
        self.assertTrue(i["status"].startswith("sent to the service desk "))
        (i,) = weekly.follow_up(self.items("a"), now=1000 + 7 * 86400)
        self.assertEqual(i["status"], "with the service desk")
        self.assertEqual(len(self.posted), 2)

    def test_a_declined_or_unreachable_responder_leaves_it_open(self):
        self.reply = 0
        (i,) = weekly.follow_up(self.items("a"), now=1000)
        self.assertEqual(i["status"], "open – the service desk did not take it")
        self.reply = None
        (i,) = weekly.follow_up(self.items("a"), now=1000)
        self.assertTrue(i["status"].startswith("open – the service desk was not reached"))

    def test_a_shared_status_is_written_once(self):
        items = weekly.follow_up(self.items("a", "b", section="hosts") + [], now=1000)
        self.assertEqual(weekly.issue_lines(items),
                         ["  ✗ a", "  ✗ b", "      → with the service desk"])

    def test_a_dry_run_sends_nothing_and_remembers_nothing(self):
        (i,) = weekly.follow_up(self.items("a"), now=1000, send=False)
        self.assertEqual(i["status"], "open – would go to the service desk")
        self.assertEqual(self.posted, [])
        self.assertFalse(os.path.exists(weekly.CONF["STATE"]))


class Answers:
    """A Prometheus that answers by what the query contains, first match first."""
    def __init__(self, *pairs):
        self.pairs, self.asked = pairs, []

    def q(self, expr, now=False, at=None):
        self.asked.append((expr, now))
        for part, rows in self.pairs:
            if part in expr:
                return rows if isinstance(rows, list) else [({}, rows)]
        return []


class ServiceDesk(unittest.TestCase):
    def setUp(self):
        self.summary, self.issues = list(weekly.summary), list(weekly.issues)
        self.addCleanup(lambda: (weekly.summary.__setitem__(slice(None), self.summary), weekly.issues.__setitem__(slice(None), self.issues)))

    def test_the_week_in_figures(self):
        prom = Answers(('solved_total{line!="3"}', 6.0), ("tickets_solved_total", 8.0), ("tickets_opened_total", 10.0), ("tickets_withdrawn_total", 1.0),
                       ("solve_seconds", [({"line": "0"}, 120.0), ({"line": "3"}, 90000.0)]),
                       ("change_merge_awaiting_approval", 1.0), ("approvals_waiting", 1.0),
                       ("oldest_awaiting", 7200.0), ("approvals_oldest", 300.0),
                       ("changes_opened_total", 12.2), ("merged_total", 9.0), ("closed_total", 9.0), ("promoted_total", 1.0),
                       ("ai_cost_usd_total", 1.5))
        text = "\n".join(weekly.desk_section(prom, 7 * 86400))
        for part in ("Tickets opened", "10", "without the owner", "6 (75%)", "mean time to solve, line 0", "2.0 min",
                     "mean time to solve, line 3", "1.0 days", "2, the oldest for 2.0 h",
                     "12 opened, 9 merged on approval, 9 closed on evidence, 1 carried over from the agent's fork",
                     "$1.50, $0.15 a ticket", "Requests the owner withdrew"):
            self.assertIn(part, text)
        self.assertNotIn("refused", text)                    # nothing was, so it is not listed
        self.assertTrue(any(line.startswith("Service desk: ") and "without the owner: 6 (75%)" in line for line in weekly.summary))
        self.assertEqual(len(weekly.issues), len(self.issues))   # the desk's faults have alert rules of their own
        self.assertTrue(all("[604800s]" in expr for expr, now in prom.asked if not now))

    def test_the_measures_stand_beside_their_targets(self):
        prom = Answers(("kpi_target", [({"kpi": "cost_per_ticket_usd"}, 0.5), ({"kpi": "first_time_approval"}, 0.8)]),
                       ("solved_cost_usd_total", [({"origin": "alert"}, 0.02), ({"origin": "person"}, 0.91)]),
                       ("ai_cost_month_usd", 7.25), ("promoted_total", 3.0), ("turned_down_total", 1.0),
                       ("approval_seconds_total", 5400.0), ("approvals_total", 3.0),
                       ("confidence_sum", [({"line": "1"}, 82.4), ({"line": "plan"}, 91.0)]))
        text = "\n".join(weekly.desk_section(prom, 7 * 86400))
        for part in ("for a solved ticket from an alert", "$0.02, target $0.50", "for a solved ticket from a person", "$0.91, target $0.50",
                     "this month so far", "$7.25", "The agent's changes approved as written", "3 of 4, target 80%",
                     "Time you took to approve", "30.0 min", "How sure the models said they were", "line 1 82%, line plan 91%"):
            self.assertIn(part, text)
        self.assertNotIn("$7.25, target", text)               # no target was set for the month, so none is shown

    def test_how_often_each_line_was_right(self):
        prom = Answers(("kpi_target", [({"kpi": "match_rate"}, 0.7)]),
                       ('result="match"', [({"line": "1"}, 8.0), ({"line": "plan"}, 1.0)]),
                       ('result=~"match|partial|miss"', [({"line": "1"}, 10.0), ({"line": "2"}, 3.0), ({"line": "plan"}, 2.0)]),
                       ('result="no-reference"', 4.0))
        text = "\n".join(weekly.desk_section(prom, 7 * 86400))
        self.assertIn("line 1 80% of 10, line 2 0% of 3, line plan 50% of 2, target 70%", text)
        self.assertIn("with nothing to compare against", text)

    def test_the_agents_advice_on_the_owners_pull_requests(self):
        prom = Answers(("advice_total", [({"verdict": "sound"}, 4.0), ({"verdict": "concerns"}, 1.0), ({"verdict": "none"}, 1.0), ({"verdict": "cannot"}, 0.0)]),
                       ("advice_scored_total", [({"result": "match"}, 3.0), ({"result": "miss"}, 1.0), ({"result": "no-reference"}, 1.0)]),
                       ("advice_cost_usd_total", 0.84), ("ai_cost_month_usd", 7.25), ("advice_cost_month_usd", 0.84))
        text = "\n".join(weekly.desk_section(prom, 7 * 86400))
        self.assertIn("The agent's advice on your pull requests", text)
        self.assertIn("4 sound, 1 with concerns, 1 that did not come; right 3 of 4 compared; $0.84", text)
        self.assertIn("$8.09", text)                          # the month is the desk's and the advice together
        self.assertNotIn("advice", "\n".join(weekly.desk_section(Answers(), 7 * 86400)))   # none given, none listed

    def test_the_notes_added_to_the_agents_view_are_listed_by_page_with_where_to_read_them(self):
        prom = Answers(("view_entries_total", [({"page": "applications/prometheus.md"}, 2.0), ({"page": "general.md"}, 1.0), ({"page": "applications/dns.md"}, 0.0)]),
                       ("view_waiting", 3.0))
        text = "\n".join(weekly.desk_section(prom, 7 * 86400))
        self.assertIn("2 on applications/prometheus.md, 1 on general.md – https://git.sogode.com/peet/homelab-agent", text)
        self.assertNotIn("dns.md", text)
        self.assertIn("Notes not yet written to the agent's view", text)
        self.assertNotIn("agent's view", "\n".join(weekly.desk_section(Answers(), 7 * 86400)))   # none added, none listed

    def test_a_week_with_nothing_divides_by_nothing(self):
        text = "\n".join(weekly.desk_section(Answers(), 7 * 86400))
        self.assertIn("–", text)
        self.assertIn("none", text)
        self.assertIn("$0.00", text)
        self.assertNotIn("a ticket", text)


class LokiPaging(unittest.TestCase):
    def test_lines_sharing_the_boundary_timestamp_are_neither_lost_nor_repeated(self):
        lines = [(10, "a"), (20, "b"), (20, "c"), (30, "d"), (40, "e")]

        def fake(url, params=None, **_):
            start = params["start"]
            page = [v for v in lines if v[0] >= start][:params["limit"]]
            return {"data": {"result": [{"stream": {}, "values": [[str(t), l] for t, l in page]}]}}

        real = weekly.get_json
        weekly.get_json = fake
        try:
            got = [l for _, _, l in weekly.loki_lines("{}", 0, 1e-6, page=2)]
        finally:
            weekly.get_json = real
        self.assertEqual(got, ["a", "b", "c", "d", "e"])


MATCHER = re.compile(r'(\w+)\s*(=~|!~|!=|=)\s*"([^"]*)"')


def series(name, labels, values, start=0, step=30):
    """A Prometheus series: 1 is up, 0 is down, one sample every `step` seconds."""
    return {"name": name, "labels": labels,
            "samples": [(start + i * step, v) for i, v in enumerate(values)]}


class FakeProm:
    """Answers the queries the report builds: a selector with matchers, the averages and
    counts over a span, and raw samples ending at a time."""
    def __init__(self, serieses, at):
        self.serieses, self.at = serieses, at

    def select(self, expr):
        m = re.match(r"(\w+)(?:\{(.*)\})?$", expr)
        name, body = m.group(1), m.group(2) or ""
        out = []
        for s in self.serieses:
            if s["name"] != name:
                continue
            labels = dict(s["labels"], __name__=name)
            ok = True
            for k, op, v in MATCHER.findall(body):
                value = labels.get(k, "")
                hit = re.fullmatch(v, value) is not None
                ok = ok and {"=": value == v, "!=": value != v, "=~": hit, "!~": not hit}[op]
            if ok:
                out.append(s)
        return out

    def q(self, expr, now=False, at=None):
        m = re.match(r"(count|avg)_over_time\((.*)\[(\d+)s\]\)", expr)
        out = []
        for s in self.select(m.group(2)):
            values = [v for _, v in s["samples"]]
            value = len(values) if m.group(1) == "count" else sum(values) / len(values)
            out.append((dict(s["labels"], __name__=s["name"]), value))
        return out

    def samples(self, expr, at):
        m = re.match(r"(.*)\[(\d+)s\]$", expr)
        span = int(m.group(2))
        return [(dict(s["labels"], __name__=s["name"]),
                 [(t, v) for t, v in s["samples"] if at - span < t <= at])
                for s in self.select(m.group(1))]


def window(host, start, end, outcome="succeeded"):
    return {"host": host, "start": start, "end": end, "outcome": outcome}


def up_of(host, values, **labels):
    return series("up", dict(instance=f"{host}.home:9100", job="node", **labels), values)


def probe(values, **labels):
    return series("probe_success", dict({"job": "blackbox", "role": "prometheus"}, **labels), values)


class PlannedDowntime(unittest.TestCase):
    def setUp(self):
        self.real_loki = weekly.loki_lines

    def tearDown(self):
        weekly.loki_lines = self.real_loki

    def figures(self, prom, selector, planned, W=600, mins=10):
        return {m["instance"]: f for m, f in weekly.week_figures(prom, selector, f"{W}s", mins, planned)}

    def test_planned_down_is_excused_and_the_rest_stays_unplanned(self):
        # 20 samples over the week, 6 down; 5 of them inside the window.
        values = [1] * 20
        for i in (5, 6, 7, 8, 9, 15):
            values[i] = 0
        prom = FakeProm([up_of("ruby", values)], at=600)
        planned = weekly.planned_down(prom, [window("ruby", 140, 300)])
        f = self.figures(prom, 'up{instance=~"ruby[.]home:.*"}', planned)["ruby.home:9100"]
        self.assertAlmostEqual(f.up, 1 - 1 / 15)     # 1 unplanned down of 15 counted samples
        self.assertAlmostEqual(f.unplanned, 0.5)
        self.assertAlmostEqual(f.planned, 2.5)

    def test_a_failed_window_excuses_nothing(self):
        values = [1] * 20
        values[5] = 0
        prom = FakeProm([up_of("ruby", values)], at=600)
        for outcome in ("failed", "refused", "shadow"):
            planned = weekly.planned_down(prom, [window("ruby", 140, 300, outcome)])
            self.assertEqual(planned, {})

    def test_an_unfinished_window_is_ignored(self):
        prom = FakeProm([up_of("ruby", [0] * 20)], at=600)
        planned = weekly.planned_down(prom, [window("ruby", 0, None, "unfinished")])
        self.assertEqual(planned, {})

    def test_the_window_is_capped_at_thirty_minutes(self):
        weekly.loki_lines = lambda *a, **k: [
            (0, {}, json.dumps({"id": "a", "phase": "started", "action": "patch:security",
                                "targets": "ruby"})),
            (7200, {}, json.dumps({"id": "a", "phase": "finished", "action": "patch:security",
                                   "outcome": "succeeded"}))]
        (w,) = weekly.patch_windows(0, 10000)
        self.assertEqual((w["start"], w["end"], w["outcome"]), (0, 1800, "succeeded"))
        # Down samples after the cap are not excused: 0 ... 1800 excused, 1830 not.
        prom = FakeProm([up_of("ruby", [0] * 100)], at=3000)
        planned = weekly.planned_down(prom, [w])
        self.assertEqual(sum(planned.values()), 60)   # samples at 30, 60, ..., 1800

    def test_overlapping_windows_count_a_sample_once(self):
        # lenora covers 100-1900 on every series, ruby's own window 1000-2800.
        prom = FakeProm([up_of("ruby", [0] * 100)], at=3000)
        planned = weekly.planned_down(prom, [window("lenora", 100, 1900),
                                             window("ruby", 1000, 2800)])
        self.assertEqual(sum(planned.values()), 90)   # the union, 120 ... 2790 seconds

    def test_lenora_excuses_every_series(self):
        prom = FakeProm([up_of("moby", [0] * 10), up_of("ruby", [0] * 10),
                         probe([0] * 10, subject="jennie", vantage="ruby", check="x")], at=300)
        planned = weekly.planned_down(prom, [window("lenora", -1, 300)])
        self.assertEqual(len(planned), 3)
        self.assertEqual(sum(planned.values()), 30)

    def test_ruby_excuses_its_probes_by_label_not_role(self):
        names = {
            "subject": probe([0] * 10, subject="ruby", vantage="jennie", check="git"),
            "vantage": probe([0] * 10, subject="jennie", vantage="ruby", check="x"),
            "peer": probe([0] * 10, instance="192.168.254.254", peer="ruby"),
            "instance": probe([0] * 10, instance="https://ruby.peetvandesande.com/", check="y"),
            "roundcube": probe([0] * 10, instance="https://mail.peetvandesande.com/",
                               service="roundcube"),
            "role only": probe([0] * 10, instance="192.168.8.50", role="ruby", check="dns"),
            "jennie's own": probe([0] * 10, subject="jennie", vantage="jennie", instance="145.1"),
        }
        prom = FakeProm(list(names.values()), at=300)
        planned = weekly.planned_down(prom, [window("ruby", 0, 300)])
        excused = {k for k, s in names.items()
                   if any(key == weekly.series_key(dict(s["labels"], __name__="probe_success"))
                          for key in planned)}
        self.assertEqual(excused, {"subject", "vantage", "peer", "instance", "roundcube"})

    def test_a_service_probe_follows_its_own_host(self):
        glpi = probe([0] * 10, instance="https://itsm.sogode.com/status.php", service="glpi")
        prom = FakeProm([glpi], at=300)
        self.assertEqual(weekly.planned_down(prom, [window("ruby", 0, 300)]), {})
        self.assertEqual(sum(weekly.planned_down(prom, [window("glpi", -1, 300)]).values()), 10)

    def test_n8n_and_git_are_not_excused_by_moby_or_forgejo(self):
        n8n = probe([0] * 10, subject="ruby", vantage="jennie", check="n8n-webhook",
                    instance="https://145.239.73.18/webhook/outside-probe")
        prom = FakeProm([n8n], at=300)
        self.assertEqual(weekly.planned_down(prom, [window("moby", 0, 300),
                                                    window("forgejo", 0, 300)]), {})

    def test_a_week_with_no_windows_reads_exactly_as_before(self):
        values = [1, 1, 0, 1, 1, 1, 0, 1, 1, 1]
        prom = FakeProm([up_of("moby", values)], at=300)
        f = self.figures(prom, 'up{instance=~"moby[.]home:.*"}', weekly.planned_down(prom, []), W=300)
        self.assertEqual(f["moby.home:9100"].up, sum(values) / len(values))
        self.assertEqual(f["moby.home:9100"].planned, 0)
        self.assertEqual(weekly.patch_line([]), "Patch windows: none; 0 min excused as planned.")

    def test_old_names_map_to_the_ovh_hosts(self):
        weekly.loki_lines = lambda *a, **k: [
            (0, {}, json.dumps({"id": "r", "phase": "started", "action": "reboot:security",
                                "targets": "vps-5ca50660"})),
            (60, {}, json.dumps({"id": "r", "phase": "finished", "action": "reboot:security",
                                 "outcome": "succeeded"})),
            (100, {}, json.dumps({"id": "j", "phase": "started", "action": "patch:security",
                                  "targets": "vps-25b6f22d"})),
            (200, {}, json.dumps({"id": "k", "phase": "started", "action": "patch:security",
                                  "targets": "moby"})),
            (300, {}, json.dumps({"id": "k", "phase": "finished", "action": "patch:security",
                                  "outcome": "failed"})),
            (400, {}, json.dumps({"id": "x", "phase": "finished", "action": "patch:security",
                                  "outcome": "succeeded"})),
            (500, {}, json.dumps({"id": "d", "phase": "started", "action": "playbook:dns",
                                  "targets": "dns"}))]
        ws = weekly.patch_windows(0, 1000)
        self.assertEqual([(w["host"], w["outcome"]) for w in ws],
                         [("ruby", "succeeded"), ("jennie", "unfinished"),
                          ("moby", "failed")])
        self.assertEqual(weekly.patch_line(ws),
                         "Patch windows: 1 succeeded (ruby); 1 failed (moby); 1 unfinished (jennie); "
                         "1 min excused as planned.")

    def test_a_loki_failure_says_so_and_the_report_goes_unadjusted(self):
        line = weekly.patch_line([], readable=False)
        self.assertIn("could not be counted", line)
        self.assertIn("as downtime", line)
        self.assertEqual(weekly.planned_down(FakeProm([], at=0), []), {})


if __name__ == "__main__":
    unittest.main()
