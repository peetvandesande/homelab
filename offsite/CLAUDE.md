# Off-site copy

restic to Hetzner Object Storage in Helsinki, the copy that survives the house
and sally together, and malware in the lab. Task 19 in `infra/README.md`.

| Host | What | Size, November 2026 |
|---|---|---|
| lexie | `/home/shared/pictures`, `Giulia`, `videos` | about 27 GB |
| moby | Nextcloud: a `pg_dump`, then the volume without previews or logs | about 19 GB |
| forgejo | a `pg_dump`, then `/var/lib/forgejo` and `/etc/forgejo` | under 40 MB |
| glpi | a `mariadb-dump`, then `/var/lib/glpi`, `/etc/glpi` and `/etc/glpi-homelab` | new, November 2026 |

| ruby | four database dumps, then the whole disk but for what can be fetched again | new, December 2026; not yet measured |

XWiki is left out for now, by choice. Everything else is rebuilt from this repo.

## ruby has its own

ruby faces the internet, and whoever holds a repository's key and password can read
all of it. So ruby has a separate repository, and shares nothing with the four lab
hosts: its own bucket, password and key, in a **Hetzner project of its own**, because
a key opens every bucket in its project. It is in Nuremberg (`nbg1`), as Helsinki had no
room for new buckets in December 2026. The secrets are `offsite-ruby/*`.

- Installed by `infra/ansible/outside.yml`, which also says what is backed up.
- It starts at 01:00 UTC, to be done before ruby's reboot window at 04:30 Paris time.
- ruby maintains and tests its own repository, at the same times as lexie does the
  lab's. Object Lock is what stops a ruby that has been taken over from deleting it.
- The role makes the bucket and the repository (`offsite prepare`), and refuses a
  bucket without Object Lock.
- The paths are `/` with exclusions, not a list, so something new on ruby is in by
  default. **A new database needs a dump** in `outside.yml`, and its raw files
  excluded: copied while it runs, they may not start again.
- OVH's nightly snapshots stay the quick way to bring back the whole server, and the
  only backup jennie has. They are watched by `ovh-backup-stale` (`apt/CLAUDE.md`,
  "Security reboots").

**Setting it up**, once: in the Hetzner console make a new project, and an S3 key in
it. Make no bucket there. Fill in `homelab-private/offsite-ruby/secrets.env`, with
`RESTIC_REPOSITORY` as `s3:https://nbg1.your-objectstorage.com/<bucket>`, run
`infra/scripts/vault.py import` for the four keys, then `outside.yml --limit ruby`.

## Working on this

`root/` mirrors what is installed on each host. `infra/ansible/offsite.yml`
installs it and says what each host backs up; it is **run by a person only**,
because the secrets are in `homelab-restricted` (`infra/README.md`, "Secrets"),
and `infra/scripts/apply.sh` lists any change here as needing one.
`tests/` covers the lock renewal and the dump checks, and runs in CI.

One script, `/usr/local/sbin/offsite`, does everything:

| Command | Where, when | Does |
|---|---|---|
| `prepare` | ruby, on each deploy | make the bucket and repository if missing, and check Object Lock |
| `backup` | the four lab hosts, nightly 03:30-04:00 UTC; ruby 01:00-01:30 | the dumps, then the paths |
| `maintain` | lexie and ruby, Sundays 07:00 UTC | clear stale restic locks, forget, prune without repacking, renew the locks, measure the bucket |
| `test` | lexie and ruby, first Sunday 09:00 UTC | read 5 GB of packs, restore the repository's dumps and 20 of the host's own files and compare them |
| `undelete --since T` | by a person | see "After a deletion" |

Each writes `offsite_*.prom` into the textfile collector. `journalctl -u
offsite-backup` (or `-maintain`, `-test`) on the host says what happened.

## The bucket

This is the lab's. ruby's is set up the same way, by `offsite prepare`.

`hel1.your-objectstorage.com`, bucket and keys in Bitwarden as
`offsite/RESTIC_REPOSITORY`, `offsite/RESTIC_PASSWORD`, `offsite/AWS_ACCESS_KEY_ID`
and `offsite/AWS_SECRET_ACCESS_KEY`. Without `RESTIC_PASSWORD` nothing in it can
be read, by anyone.

Versioning and Object Lock were set when it was created; on 10 November 2026 a
default retention of **90 days in compliance mode** was added. A test object,
`lock-test/2026-11-10.txt`, proved it: deleting the version is refused even
with the governance bypass header, shortening its lock is refused, and a plain
delete only adds a delete marker over a version that stays readable.

A lifecycle rule, `expire-noncurrent`, removes a version one day after it stops
being current, once its lock allows, and then the empty delete marker; without
it, what restic deletes would be billed for ever. The test object's version has
been non-current since 10 November, so it is also the proof that the rule
respects the lock: it must still be readable until 8 February 2027. On
12 November 2026 it was: non-current, `COMPLIANCE` until 8 February, and a
delete of the version with the governance bypass header was refused.

**Why the locks are renewed.** The default lock runs from upload, so a photo
uploaded once would become deletable 90 days later. `maintain` renews every
current version with under 80 days left back to 90, so anything current at a
weekly run stays undeletable for at least 73 days. What restic itself deletes
is no longer current, so it is not renewed and expires on its own. The renewal
uses the same key as restic: the key could extend a lock but never shorten one.

Hetzner answers the odd request with a timeout or drops a download midway, as on
the first run on 10 November 2026: restic retries on its own, and the renewal
retries each object and then carries on, publishing `offsite_lock_renew_failures`
and failing the run, so the next one tries again. A renewal of about 2,700 objects
takes some 20 minutes; that is Hetzner's latency, not a fault.

A dropped request can also leave a restic lock file in the bucket after a
backup that otherwise succeeded. `forget` then waits two hours on it and fails,
which happened on 22 and 29 November 2026 – locks left by moby and forgejo – so
`maintain` runs `restic unlock` first. It removes only locks not refreshed for
30 minutes, so a backup still running keeps its own.

What this does not cover: someone with the Hetzner *account* login can close the
account. Its password and 2FA are in the owner's Bitwarden vault only, never in
the lab.

## First run

For the lab's repository only; ruby's is made by the role. After `offsite.yml` has
run, once, on lexie:

```
set -a; . /etc/offsite/offsite.env; set +a
RESTIC_CACHE_DIR=/var/cache/restic restic init
```

Then start `offsite-backup` on each host (`systemctl start --no-block
offsite-backup`) rather than waiting for the night; the first upload takes hours.
The alert rules in `grafana/` follow the first backup, because their staleness
rules treat NoData as alerting.

## Restoring

From any machine with restic and the four secrets – `offsite/*`, or `offsite-ruby/*`
for ruby, whose host name in restic is `vps-5ca50660`:

```
restic snapshots                                   # --host lexie|moby|forgejo|glpi
restic restore <id> --target /restore --include /home/shared/pictures/2024
restic dump <id> /nextcloud.sql > nextcloud.sql   # the dumps are tagged "dump"
```

Downloads are billed beyond about 1.1 TB a month, so a full restore costs
nothing extra. After restoring Nextcloud's files, load the dump and run
`occ files:scan --all`: the dump is taken before the files, so a file newer
than it is otherwise invisible.

ruby's dumps are `mariadb.sql` (every database of its own MariaDB, accounts included),
`wordpress.sql`, `roundcube.sql` and `cal.sql`. To rebuild it on a new server: restore
`/etc`, `/opt`, `/usr/local`, `/home`, `/root`, `/var` and `/srv` over a fresh Debian
with the same packages, start the databases empty, load the dumps, then start the
rest. `cal.sql` is only readable with `/opt/cal/.env`, which is in the files.

## After a deletion

Malware with the key can make the repository look empty by writing delete
markers. The versions beneath stay locked. Stop the timers on every host
that uses the repository first, so nothing writes over the evidence, then:

```
offsite undelete --since 2026-11-10T00:00     # dry run: counts the markers
offsite undelete --since 2026-11-10T00:00 --apply
restic check
```

Pick a time before the damage started. Objects written since then are counted,
not changed: they can be a new snapshot of encrypted files, so restore from a
snapshot older than `T` and leave those alone. restic's own lock files are
skipped, since it deletes them after every run.

## Pricing

As given by Hetzner on 10 November 2026, excluding VAT:

| Item | Price | Included |
|---|---|---|
| Base | €0.0104 per hour of runtime, at most €6.49 a month | – |
| Storage | €0.0087 per TB-hour beyond the included amount | 1 TB-hour per hour of runtime, so 1 TB held all month |
| Egress | €1.00 per TB beyond the included amount | 1.5 GB per hour of runtime, about 1.1 TB a month |
| Ingress, and traffic inside `eu-central` | Free | – |

- The included amounts are pooled over the month, not per hour.
- Every object is billed as at least 64 kB.
- The base price is per account, so ruby's project adds none, and the included
  amounts are shared by both buckets.
- Hetzner's own limits per bucket: 750 requests/s, 10 Gbit/s and 256 parallel
  sessions per source IP.

## Limits that follow from it

1. **Uploads are not throttled for cost.** Ingress is free. If a cap is ever
   needed it is to spare the home uplink, and is set from a measurement.
2. **Routine downloads are a fixed size, not a share**: each monthly `test`
   reads 5 GB of packs plus the dumps and 20 files, well under 1% of what is
   included, and cannot grow with the repository.
3. **A restore by a person is never throttled.** Restoring everything is inside
   the included egress; a slower restore saves nothing.
4. **Prune never repacks** (`--max-repack-size 0 --max-unused unlimited`).
   Repacking downloads packs and rewrites objects that Object Lock keeps
   anyway, so it costs egress and saves no storage.
5. **Keep restic's default pack size** (16 MiB). Smaller packs mean more
   objects, and anything under 64 kB is billed as 64 kB.
6. **Alert at 80% of the included storage**, both buckets together, measured by
   `maintain` over every version, since locked versions are billed until their
   lock expires. Egress is not measured – Hetzner exposes no figure – and is
   bounded by 2 and 3 instead.

At about 50 GB plus 90 days of locked versions, this stays inside the €6.49 base.
