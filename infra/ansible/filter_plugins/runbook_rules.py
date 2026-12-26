"""Filter: what each host must allow, read from runbooks/root/etc/runbook/rules.toml.

The rules file is the only list of hosts and units. The runbook_target role and the
runbook role (the engine's address list) both read it through this, so a rule and the
permission it needs cannot drift apart. A live rule counts, and so does one that waits
for an approval, since the engine must be able to carry it out once the owner has
approved it. A shadow rule acts on nothing, so it asks nothing of a host.
"""
import tomllib


def runbook_targets(text):
    """{host: {"restart-unit": [units], "rerun-job": [units], "restart-services": bool, ...}}"""
    targets = {}
    for rule in tomllib.loads(text).get("rule", []):
        if rule.get("mode") not in ("live", "approval"):
            continue
        kind = rule["runbook"]
        if "units" in rule:
            pairs = {host: list(units) for host, units in rule["units"].items()}
        elif "hosts" in rule:
            pairs = {host: [] for host in rule["hosts"]}
        else:
            pairs = {rule["host"]: [rule["unit"]] if rule.get("unit") else []}
        for host, units in pairs.items():
            entry = targets.setdefault(host, {"restart-unit": [], "rerun-job": [],
                                              "restart-services": False, "free-disk": False,
                                              "noop": False, "reboot": False})
            if kind in ("restart-unit", "rerun-job"):
                entry[kind] = sorted(set(entry[kind]) | set(units))
            else:
                entry[kind] = True
    return targets


class FilterModule:
    def filters(self):
        return {"runbook_targets": runbook_targets}
