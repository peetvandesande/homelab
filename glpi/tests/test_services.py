"""Tests for glpi/services.json, the lab's one list of hosts and services.

Run: python3 -m unittest discover -s glpi/tests

The file is JSON so that Ansible, this test and the service desk program all
read it without an extra package. Duplicate keys are rejected on load, because
json would otherwise keep the last one silently.
"""
import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SERVICES = ROOT / "glpi/services.json"
ENROL = ROOT / "ca/scripts/enrol.sh"
VARS = ROOT / "infra/ansible/roles/glpi/vars/main.yml"
PROMETHEUS = ROOT / "prometheus/root/etc/prometheus/prometheus.yml"

# Jobs that cover many services, so no single service owns them.
SHARED_JOBS = {"node", "alloy", "blackbox", "outside-node"}
TYPES = {"Infrastructure", "Platform", "Application", "Public site", "Monitoring", "Automation"}
CRITICALITY = {"critical", "high", "medium", "low"}
MANUAL = {"Computer", "NetworkEquipment"}
HOST_KEYS = {"name", "inventory_name", "runs_on", "manual"}
SERVICE_REQUIRED = {"key", "name", "type", "criticality", "summary", "hosts", "depends_on", "jobs", "probes", "units", "docs"}
SERVICE_KEYS = SERVICE_REQUIRED | {"url"}


def reject_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError(f"duplicate key {key!r}")
        seen[key] = value
    return seen


def load():
    return json.loads(SERVICES.read_text(), object_pairs_hook=reject_duplicate_keys)


def fleet_hosts():
    """Names from the FLEET array in enrol.sh, the list every enrolled host is in."""
    block = re.search(r"^FLEET=\((.*?)^\)", ENROL.read_text(), re.S | re.M).group(1)
    return {m.group(1) for m in re.finditer(r'^\s*"\S+\s+([^\s"]+)[^"]*"', block, re.M)}


def prometheus_jobs():
    return set(re.findall(r"^\s*-?\s*job_name:\s*'?([^'\s]+)'?", PROMETHEUS.read_text(), re.M))


def prometheus_label_values():
    """Values of the `service` and `check` labels, which the probes name."""
    return set(re.findall(r"\b(?:service|check):\s*([^,}\s]+)", PROMETHEUS.read_text()))


def find_cycle(graph):
    """Return one dependency cycle as a list of keys, or None."""
    state = {}
    stack = []

    def visit(node):
        state[node] = "open"
        stack.append(node)
        for dep in graph.get(node, ()):
            if state.get(dep) == "open":
                return stack[stack.index(dep):] + [dep]
            if dep not in state:
                found = visit(dep)
                if found:
                    return found
        stack.pop()
        state[node] = "done"
        return None

    for node in graph:
        if node not in state:
            found = visit(node)
            if found:
                return found
    return None


class Inventory(unittest.TestCase):
    def setUp(self):
        self.data = load()
        self.hosts = self.data["hosts"]
        self.services = self.data["services"]
        self.host_names = [host["name"] for host in self.hosts]
        self.keys = [service["key"] for service in self.services]

    def test_top_level_shape(self):
        self.assertEqual(set(self.data), {"hosts", "services"})

    def test_every_fleet_host_is_listed(self):
        missing = fleet_hosts() - set(self.host_names)
        self.assertFalse(missing, f"FLEET hosts missing from services.json: {sorted(missing)}")

    def test_host_names_are_unique(self):
        self.assertEqual(len(self.host_names), len(set(self.host_names)))

    def test_host_keys_and_values(self):
        for host in self.hosts:
            with self.subTest(host=host.get("name")):
                self.assertTrue(set(host) <= HOST_KEYS, set(host) - HOST_KEYS)
                self.assertIn("name", host)
                if "manual" in host:
                    self.assertIn(host["manual"], MANUAL)
                if "runs_on" in host:
                    self.assertIn(host["runs_on"], self.host_names)

    def test_service_keys_and_values(self):
        for service in self.services:
            with self.subTest(service=service.get("key")):
                keys = set(service)
                self.assertTrue(keys <= SERVICE_KEYS, keys - SERVICE_KEYS)
                self.assertTrue(SERVICE_REQUIRED <= keys, SERVICE_REQUIRED - keys)
                self.assertIn(service["type"], TYPES)
                self.assertIn(service["criticality"], CRITICALITY)
                self.assertRegex(service["key"], r"^[a-z0-9]+(-[a-z0-9]+)*$")

    def test_names_are_unique_and_safe_in_a_ticket_line(self):
        # The ticket rule reads `Service: <name>` out of text that may be plain, HTML
        # or HTML-escaped, and stops at a newline, `<` or `&`; a name with one would be
        # cut short. A double quote would break the API's filter.
        names = [service["name"] for service in self.services]
        self.assertEqual(len(names), len({name.lower() for name in names}), "service names must be unique")
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(name, name.strip())
                self.assertFalse(re.search(r'[\r\n<>&"]', name), f"{name!r} has a newline, < > & or a quote")

    def test_keys_are_unique(self):
        self.assertEqual(len(self.keys), len(set(self.keys)))

    def test_hosts_of_services_are_defined(self):
        for service in self.services:
            undefined = set(service["hosts"]) - set(self.host_names)
            self.assertFalse(undefined, f"{service['key']} names undefined hosts {sorted(undefined)}")

    def test_dependencies_are_defined(self):
        for service in self.services:
            undefined = set(service["depends_on"]) - set(self.keys)
            self.assertFalse(undefined, f"{service['key']} depends on undefined {sorted(undefined)}")

    def test_no_dependency_cycle(self):
        graph = {service["key"]: service["depends_on"] for service in self.services}
        cycle = find_cycle(graph)
        self.assertIsNone(cycle, f"dependency cycle: {' -> '.join(cycle or [])}")

    def test_docs_exist(self):
        for service in self.services:
            self.assertTrue((ROOT / service["docs"]).is_file(), f"{service['key']}: {service['docs']}")


class TicketRule(unittest.TestCase):
    def test_pattern_finds_every_name_in_every_storage_form(self):
        """The rule's regex, as GLPI runs it (flags s and i added), on plain, HTML and escaped text."""
        raw = re.search(r"pattern: '/(.*)/m'", VARS.read_text()).group(1)
        pattern = re.compile(raw, re.M | re.S | re.I)
        for service in load()["services"]:
            name = service["name"]
            for text in (
                f"Alert\nService: {name}\nmore",
                f"<p>Service: {name}</p><p>x</p>",
                f"&lt;p&gt;Service: {name}&lt;/p&gt;&lt;p&gt;a &amp; b&lt;/p&gt;",
                f"Service:   {name}  ",
            ):
                with self.subTest(name=name, text=text):
                    self.assertEqual(pattern.search(text).group(1), name)
        self.assertIsNone(pattern.search("No service is named here"))


class Prometheus(unittest.TestCase):
    def setUp(self):
        self.services = load()["services"]

    def test_every_job_has_an_owner_or_is_shared(self):
        owned = {job for service in self.services for job in service["jobs"]}
        orphans = prometheus_jobs() - owned - SHARED_JOBS
        self.assertFalse(orphans, f"jobs in prometheus.yml with no service: {sorted(orphans)}")

    def test_every_owned_job_exists_in_prometheus(self):
        owned = {job for service in self.services for job in service["jobs"]}
        unknown = owned - prometheus_jobs()
        self.assertFalse(unknown, f"services name jobs prometheus.yml lacks: {sorted(unknown)}")

    def test_every_probe_exists_in_prometheus(self):
        probes = {probe for service in self.services for probe in service["probes"]}
        unknown = probes - prometheus_label_values()
        self.assertFalse(unknown, f"probes prometheus.yml lacks: {sorted(unknown)}")


if __name__ == "__main__":
    unittest.main()
