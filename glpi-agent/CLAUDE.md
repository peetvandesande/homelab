# glpi-agent

The **GLPI agent** on every enrolled host and on ruby, jennie and sally, sending its inventory – hardware,
packages, network, storage – to GLPI at `https://glpi.home/front/inventory.php`
once a day.
One directory for every host, like `node-exporter/` and `apt/`.

| | |
|---|---|
| Role | `infra/ansible/roles/glpi_agent`, in `fleet.yml` (applied on merge) and `outside.yml` and `sally.yml` (by a person) |
| Version | `glpi_agent_version` and `glpi_agent_sha256` in the role's `vars/main.yml` |
| Package | `glpi-agent_<version>-1_all.deb` from the GitHub release, inventory task only |
| Files | `root/` mirrors the host |
| GLPI side | native inventory, `enabled_inventory` owned by the `glpi` role |

```
/etc/glpi-agent/homelab-root-g2.crt                the lab root, the only one the agent trusts
/etc/glpi-agent/conf.d/homelab.cfg                 server, CA, inventory only, no listener
/etc/glpi-agent/conf.d/lxc.cfg                     containers only: leave lenora's devices out
/etc/systemd/system/homelab-glpi-agent.{service,timer}   the daily run
/usr/local/sbin/homelab-glpi-agent                 runs the agent, publishes the metric
/var/lib/glpi-agent/                               the agent's device id – keeps the host one asset
```

## Working on this

**Upgrading** is a PR that bumps the two vars; the digest is the one GitHub
lists against the `.deb` on the release page. The role installs it when the
installed version differs, and the merge sends a fresh inventory.

**An inventory now:** `systemctl start homelab-glpi-agent` on the host, then
`journalctl -u homelab-glpi-agent`.

**Which hosts:** the `fleet` group – everything in `FLEET`. The runner reaches
all but pistis, lenora, talos, lexie and hermes; a person runs
`fleet.yml --limit` for those. The router, the ONT and Home Assistant OS cannot
run one.

**sally** is outside `FLEET` by design and gets it from `sally.yml`, run by a
person while it is on. A daily run missed while it was off is sent at the next
boot.
It is on from 01:00 UTC to about 05:15, so a drop-in
(`homelab-glpi-agent.timer.d/sally.conf`, installed only for the `backup` group)
sets the run to 01:00 plus up to two hours, not the fleet's six.

**ruby and jennie** get it from `outside.yml`, run by a person. They resolve
`glpi.home` through the tunnels' DNS to glpi's ULA and reach it over the
tunnel; `itsm.sogode.com` from there would be ruby itself, whose vhost refuses
them.

**A merge reaches the fleet only.** A change to the role or to `root/` gets to
sally, ruby and jennie when a person runs `sally.yml` and `outside.yml`, and
`apply.sh` says so: the change in GLPI stays in review until those runs are in
the action log. sally's drop-in waits for `sally.yml` alone.

## Invariants

1. **The packaged daemon is masked, before the package is installed.** It runs
   an HTTP listener on :62354 on every address, which is how GLPI asks for an
   inventory on demand, and the package starts it on install. Nothing here
   needs that, so a timer runs the agent once a day instead.

2. **The agent exits 0 when GLPI refuses the inventory**, or cannot be reached:
   it logs the error and carries on. `homelab-glpi-agent` reads the outcome from
   the log instead – success is a `New inventory` line and no `[error]` line –
   publishes it as `glpi_agent_*` in the textfile collector, and exits 1 on
   failure. The unit retries twice, two minutes apart, before it is left
   failed.

3. **The agent posts to `glpi.home`, not `itsm.sogode.com`**, and trusts the
   lab root alone, from its own copy in `/etc/glpi-agent` – ruby and jennie
   are not enrolled and have no other. themis, delphi and pythia resolve
   through the router, which answers `itsm.sogode.com` publicly – ruby, with a
   Let's Encrypt certificate – so on those three the first deploy failed
   verification on 7 December 2026. `glpi.home` is glpi from every host, and
   glpi's certificate carries it.

4. **Inventory is unauthenticated, and reachable from the lab and the VPN
   only.** GLPI's `auth_required` is `none`; ruby's vhost returns 403 to the
   internet, so only home and VPN ranges can post. Anyone on those could post
   a fake asset. Basic auth would close that at the cost of a shared secret on
   every host.

5. **A container leaves out the hardware categories** (`lxc.cfg`). It sees
   lenora's USB and PCI devices and would report them as its own; the USB ones
   become peripherals every container links to, and on 7 December 2026 the
   first deploy had nine containers fighting over those rows, failing with
   MySQL error 1020. lenora's own agent reports its hardware.

6. **A deploy staggers the first run** over ten minutes, a fixed point per
   host, for the same reason: GLPI does not take many inventories at once
   well. The daily timer spreads them over six hours. It clears the unit's
   failed state and start limit first: the retries of an earlier failure count
   against the limit (three starts an hour), and on 7 December 2026 they left
   six hosts refusing the deploy's run with `start-limit-hit`.

7. **`/var/lib/glpi-agent` holds the device id** that makes a host the same
   asset in GLPI from one run to the next. A rebuilt host gets a new id, and
   GLPI matches it to the old asset by its import rules (serial, UUID, name) –
   check for a duplicate after a rebuild.

## Monitoring

- `glpi-inventory-stale` (`grafana/.../alerting/glpi-agent.yaml`): no accepted
  inventory from a host for 50 hours.
- `systemd-unit-failed`: a run that failed after its retries.
- The agent's log is in the journal, so `{host="<name>", unit="homelab-glpi-agent.service"}`
  in Loki.
