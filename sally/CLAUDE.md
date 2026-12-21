# sally

Proxmox Backup Server on bare metal, `sally.home`. The backup destination for
the lab; `infra/README.md` holds the decisions, including that it stays out of
reach of anything automated that could destroy backups.

`scripts/deploy.sh` puts the proxy on the lab CA and `scripts/verify.sh` checks
it. `scripts/backups.sh` sets up retention, the token and the storage; the
nightly jobs belong to the `lenora` role (`infra/ansible/platform.yml`). `root/`
mirrors the files this repo owns on the host, and `lenora/` those on lenora.
The GLPI agent comes from `infra/ansible/sally.yml`, run by a person like the rest.

**Upgrades** are by hand, while no task is running: `apt-get dist-upgrade`, then a
reboot if it brought a kernel. Nothing automated can do it.

## How a night goes

| When | What |
|---|---|
| 01:00 UTC | The BIOS powers sally on (Power Management, Auto On Time). Its clock is UTC |
| 03:30 local | lenora's jobs `sally-infrastructure`, `sally-production` and `sally-non-production` back up their pools, one after another. The lab pools are left out |
| 04:30, 04:45 | Prune (7 daily, 4 weekly, 6 monthly), then garbage collection |
| Sun 05:00 | Verify |
| 2nd Sun 05:05 | Scrub |
| After 05:15 | Power-off, once nothing has been busy for 20 minutes |

**sally is meant to be down for most of the day.** An unanswered ping, a failed
scrape of its `sally` job or a failed reachability check outside that window is
expected, not an outage. What counts as a fault is a night's backups not running
(invariant 7) or sally being off between 01:00 and about 05:30 UTC.

Keep it on: log in, or `touch /run/sally-hold`. `scripts/power-schedule.sh off`
stops the power-off altogether.

## Access

Root SSH accepts only the key in the owner's Bitwarden vault, through the
Bitwarden desktop app's SSH agent with authorisation set to ask every time. The
key is never on disk, and each use needs a person to approve a pop-up, so nothing
automated can reach this host. Decline a pop-up you did not cause.

```sh
ssh -o IdentityAgent=~/.bitwarden-ssh-agent.sock -o IdentitiesOnly=yes -i ~/.ssh/sally.pub root@sally.home
SSH_AUTH_SOCK=~/.bitwarden-ssh-agent.sock sally/scripts/power-schedule.sh off
```

`sally.pub` is the public half, copied from the same vault item. Its fingerprint
is `SHA256:vr1UyIm9zWOkxUO29KZ5NFu9L/XjTczaV3V9tPEx8RI`.

## Restoring

In the Proxmox UI: storage `sally` on lenora, Backups, pick one, Restore. By
command: `pvesm list sally --vmid <id>`, then `pct restore <id> <volume>
--storage ssdpool` for a container or `qmrestore <volume> <id>` for a VM. sally
must be on: power it on, then `touch /run/sally-hold`.

If lenora was rebuilt: run `infra/scripts/vault.py pull` on the workstation,
which restores the encryption key to the cache, then `scripts/backups.sh`, which
reconnects lenora using that key and makes a new token.

`homelab-backup-restore-test` on lenora proves this monthly with pythia.

## Invariants

1. **Not in `FLEET`.** Every script that reads `FLEET` in `ca/scripts/enrol.sh`
   acts on the whole list, and `responder/scripts/hosts.sh` would give the alert
   responder an account here. Enrol it by hand, as `ca/scripts/enrol.sh <ip>
   sally`; `--all` will not reach it.

2. **Clients must not pin the certificate's fingerprint.** Certificates here
   last 30 days and renew daily, so a pinned fingerprint breaks backups at the
   next renewal. Leave `fingerprint` unset on the client; a host that trusts the
   lab root verifies sally by chain.

3. **`proxy.pem` and `proxy.key` are `root:backup 0640`.** The proxy runs as
   `backup`. The renewal hook sets this; `verify.sh` asserts it.

4. **Reload, not restart, on renewal.** The hook runs daily and a restart
   could interrupt a backup in progress.

5. **lenora's token cannot delete.** It has the `DatastoreBackup` role, so prune
   jobs run on sally. Do not give it more to make something convenient.

6. **Never let `backups.sh` make a new encryption key while backups exist.** It
   reuses the key in the cache and stops if lenora holds a different one. The key
   is `pbs/sally-encryption-key` in Bitwarden.

7. **A missed backup is detected on lenora, not here.** sally is off for most
   of the day, so its `sally` Prometheus job is outside the target-down rules.
   `homelab-backup-hook` publishes each guest's last good backup at the start
   and end of every job, and a guest below 9000 in none of the three pools reads
   as never backed up, which alerts. CT 199, the restore test's temporary copy,
   is left out. The other way round is watched: on for 7 hours on end, two
   past its schedule, fires `sally-on-too-long` (`grafana/`), and the weekly
   report judges the `sally` job by its longest day, never its uptime
   (`SCHEDULED_JOBS` in `estate-report/`).

8. **Guests are backed up by pool, not by a list of ids.** A new guest is in a
   job because `--pool` put it in one, so nothing needs editing when it is made.
   Until 14 November 2026 the job named its guests, and glpi went two days
   unprotected because nobody added it.
