"""Tests for servicedesk/root/etc/service-desk/alerts.json, how the service desk files each alert.

Run: python3 -m unittest discover -s servicedesk/tests

Every Grafana alert rule must have an entry, so the service desk never meets an
alert it does not know how to file. The heartbeat rule is left out: it goes to
Healthchecks.io, not to the phone, and is never filed. The rule is found by its
heartbeat label, not by its title. Two alerts that are not Grafana rules are
required as well.

A missed backup is a warning that files as a Medium ticket, by the owner's decision
of 25 December 2026: the three rules are checked for their severity and their service.
"""
import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
ALERTING = ROOT / "grafana/root/etc/grafana/provisioning/alerting"
ALERTS = ROOT / "servicedesk/root/etc/service-desk/alerts.json"
SERVICES = ROOT / "glpi/services.json"

# Alerts that are not Grafana rules: the weekly estate report and the runbook engine's test alert.
NOT_GRAFANA = {"Weekly report", "Runbook engine test"}
CATEGORIES = {
    "Availability", "Capacity", "Certificates", "Backups", "DNS", "Network",
    "Security and patching", "Monitoring", "Mail", "Application",
}
ENTRY_KEYS = {"category", "service"}
# A backup that did not happen: to sally, at OVH, and off-site.
MISSED_BACKUP = {"Guest has no recent backup", "OVH has no recent backup of a server", "Off-site backup is stale"}


def grafana_rules():
    """(title, is_heartbeat) for every rule in the provisioning files."""
    rules = []
    for path in sorted(ALERTING.glob("*.yaml")):
        # Each rule starts with "- uid:"; split there so title and labels are read per rule.
        for block in re.split(r"^\s*- uid:", path.read_text(), flags=re.M)[1:]:
            title = re.search(r'^\s*title:\s*"([^"]+)"\s*$', block, re.M)
            if not title:
                continue
            heartbeat = re.search(r'^\s*heartbeat:\s*"true"\s*$', block, re.M) is not None
            rules.append((title.group(1), heartbeat))
    return rules


def severities():
    """{title: severity} for every rule that carries one."""
    found = {}
    for path in sorted(ALERTING.glob("*.yaml")):
        for block in re.split(r"^\s*- uid:", path.read_text(), flags=re.M)[1:]:
            title = re.search(r'^\s*title:\s*"([^"]+)"\s*$', block, re.M)
            severity = re.search(r"^\s*severity:\s*(\w+)\s*$", block, re.M)
            if title and severity:
                found[title.group(1)] = severity.group(1)
    return found


def expected_titles():
    titles = {title for title, heartbeat in grafana_rules() if not heartbeat}
    return titles | NOT_GRAFANA


def service_keys():
    return {service["key"] for service in json.loads(SERVICES.read_text())["services"]}


def load_alerts():
    return json.loads(ALERTS.read_text())


class AlertMapTest(unittest.TestCase):
    def setUp(self):
        self.alerts = load_alerts()

    def test_every_grafana_alert_is_filed(self):
        missing = sorted(expected_titles() - set(self.alerts))
        self.assertEqual(missing, [], "alerts with no entry in alerts.json")

    def test_no_entry_for_a_missing_alert(self):
        unknown = sorted(set(self.alerts) - expected_titles())
        self.assertEqual(unknown, [], "entries naming an alert that no longer exists")

    def test_categories_are_known(self):
        bad = {title: entry.get("category") for title, entry in self.alerts.items()
               if entry.get("category") not in CATEGORIES}
        self.assertEqual(bad, {}, "categories not in the list")

    def test_services_are_known(self):
        keys = service_keys()
        bad = {title: entry["service"] for title, entry in self.alerts.items()
               if "service" in entry and entry["service"] not in keys}
        self.assertEqual(bad, {}, "service keys not in glpi/services.json")

    def test_entries_have_only_known_fields(self):
        bad = {title: sorted(set(entry) - ENTRY_KEYS) for title, entry in self.alerts.items()
               if set(entry) - ENTRY_KEYS}
        self.assertEqual(bad, {}, "unexpected fields")

    def test_heartbeat_is_found_by_its_label(self):
        heartbeats = [title for title, heartbeat in grafana_rules() if heartbeat]
        self.assertEqual(len(heartbeats), 1, "exactly one rule carries the heartbeat label")
        self.assertNotIn(heartbeats[0], self.alerts)


class MissedBackupTest(unittest.TestCase):
    """The desk files a critical as Critical whatever its service, and a warning as Medium only
    on a service of high criticality, so both halves have to hold."""

    def test_a_missed_backup_is_a_warning(self):
        found = severities()
        self.assertEqual({title: found.get(title) for title in MISSED_BACKUP},
                         {title: "warning" for title in MISSED_BACKUP})

    def test_its_ticket_is_medium(self):
        criticality = {s["key"]: s["criticality"] for s in json.loads(SERVICES.read_text())["services"]}
        alerts = load_alerts()
        self.assertEqual({title: criticality.get(alerts[title].get("service")) for title in MISSED_BACKUP},
                         {title: "high" for title in MISSED_BACKUP})


if __name__ == "__main__":
    unittest.main()
