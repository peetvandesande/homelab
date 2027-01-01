"""What each host must allow the runbook engine, as the roles read it from rules.toml."""
import importlib.util
import pathlib
import unittest

PLUGIN = pathlib.Path(__file__).resolve().parents[1] / "ansible" / "filter_plugins" / "runbook_rules.py"
spec = importlib.util.spec_from_file_location("runbook_rules", PLUGIN)
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)

RULES = """
[[rule]]
name = "a"
alert = "A"
runbook = "restart-unit"
mode = "{mode}"
units = {{ themis = ["x.service"] }}

[[rule]]
name = "b"
alert = "B"
runbook = "free-disk"
mode = "live"
hosts = ["moby"]
"""


class Targets(unittest.TestCase):
    def test_a_live_rule_and_one_that_waits_for_an_approval_are_granted(self):
        for mode in ("live", "approval"):
            targets = plugin.runbook_targets(RULES.format(mode=mode))
            self.assertEqual(targets["themis"]["restart-unit"], ["x.service"], mode)
            self.assertTrue(targets["moby"]["free-disk"])

    def test_a_reboot_is_granted_only_where_a_rule_names_the_host(self):
        rules = RULES.format(mode="live") + '\n[[rule]]\nname = "c"\nrunbook = "reboot"\nmode = "approval"\nhosts = ["moby"]\n'
        targets = plugin.runbook_targets(rules)
        self.assertEqual((targets["moby"]["reboot"], targets["themis"]["reboot"]), (True, False))
        shipped = plugin.runbook_targets((PLUGIN.parents[3] / "runbooks" / "root" / "etc" / "runbook" / "rules.toml").read_text())
        self.assertEqual({host for host, grant in shipped.items() if grant["reboot"]},
                         {"themis", "delphi", "pythia", "prometheus", "grafana", "loki", "moby", "jellyfin", "navidrome", "forgejo", "glpi"})

    def test_a_shadow_rule_asks_nothing_of_a_host(self):
        self.assertEqual(list(plugin.runbook_targets(RULES.format(mode="shadow"))), ["moby"])

    def test_the_shipped_rules_never_reach_the_ca_the_hypervisor_or_outside(self):
        shipped = PLUGIN.parents[3] / "runbooks" / "root" / "etc" / "runbook" / "rules.toml"
        self.assertFalse(set(plugin.runbook_targets(shipped.read_text())) & {"pistis", "lenora", "ruby", "jennie"})


if __name__ == "__main__":
    unittest.main()
