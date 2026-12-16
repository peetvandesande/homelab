# glpi

GLPI, the lab's ITSM suite – assets, tickets, changes and problems – on its own
LXC, **CT 304, `glpi.home`, 192.168.8.63**, in the `Production` pool. It knows
itself by one name, **`itsm.sogode.com`**, which inside the lab resolves to glpi
by split-horizon (`dns/ansible/group_vars/all.yml`, "itsm.sogode.com"). Its mail
is the mailbox `helpdesk@itsm.sogode.com` on ruby.

| | |
|---|---|
| Guest | `infra/tofu/guests.tf`, `glpi` – created by OpenTofu, MAC `BC:24:11:47:4C:50` |
| Role | `infra/ansible/roles/glpi`, in `apps.yml`, applied on merge |
| Files | `root/` mirrors the host |
| Version | `glpi_version` and `glpi_sha256` in the role's `vars/main.yml` |
| Secrets | `homelab-private/glpi/secrets.env`: `ADMIN_PASSWORD`, `MAIL_PASSWORD` |
| Backups | sally nightly (the whole guest); off-site by `offsite.yml` |
| Public side | `ruby/`, the vhost on ruby, installed by `outside.yml` |

```
/opt/glpi/glpi-<version>/        each release, root-owned; current -> the one in use
/etc/glpi/                       config_db.php, glpicrypt.key, local_define.php
/etc/glpi-homelab/               the passwords the role generates; applied-settings hashes
/var/lib/glpi/files/             documents, sessions, cache (GLPI_VAR_DIR)
/var/lib/glpi/marketplace/       plugins (GLPI_MARKETPLACE_DIR)
/var/log/glpi/                   GLPI's own logs
```

nginx on :443 with the lab certificate (which carries `itsm.sogode.com`),
php8.4-fpm, MariaDB on its socket, and `glpi-cron.timer` running GLPI's
automatic actions every minute.

## Working on this

**Upgrading** is a PR that bumps `glpi_version` and `glpi_sha256` (the release's
`.tgz` digest on GitHub). The role unpacks the new release beside the old one,
puts GLPI in maintenance mode, switches `/opt/glpi/current`, runs `db:update`
and leaves maintenance mode. The previous release stays in `/opt/glpi`: a
rollback is the link back plus a restore of the database from sally, since
`db:update` does not run backwards. Read the release notes for a major version
first; plugins lag behind them.

**Plugins** come from the Marketplace in GLPI's UI (Setup > Plugins) and live in
`/var/lib/glpi/marketplace`, outside the code, so an upgrade keeps them. A
plugin that is not on the Marketplace is unpacked there by hand. They are state,
like tickets, and are backed up with them.

**Inventory** is GLPI's native one, at `/front/inventory.php`: every enrolled
host's agent posts there daily (`glpi-agent/CLAUDE.md`). The role owns
`enabled_inventory` (`glpi_inventory_settings`); the rest of Administration >
Inventory is the UI's.

**Configuration through the UI is fine** for everything the role does not set:
it owns the settings in `glpi_settings` (URL, API, notification addresses,
SMTP) and the one mail collector in `glpi_collector`, and leaves the rest of
GLPI alone. A change made in the UI to one of those is overwritten only when the
role's own values change – see invariant 4.

**Console:** `runuser -u www-data -- php /opt/glpi/current/bin/console` on glpi.
Never as root: files it creates become unwritable to php-fpm.

## Invariants

1. **The web installer is deleted from every release.** `install/install.php`
   would let anyone who reaches it reinstall over the database. The role removes
   it after unpacking; a hand-unpacked release would bring it back.

2. **GLPI's default accounts are disabled**, not deleted: `glpi`, `tech`,
   `normal` and `post-only`, whose passwords everyone knows. The owner's account
   is `peet`, Super-Admin, created with `ADMIN_PASSWORD` and the owner's to change
   from then on – the role never resets it, so Bitwarden can fall behind it.
   GLPI also gives every new account Self-Service; the role makes Super-Admin
   the default for `peet` and `homelab-automation`, or a login starts in the
   simple interface and the API lacks its rights.

3. **The REST API answers this host only, for the role.** It is enabled, with
   password login, because mail collectors have no console command: the role
   writes the collector through it, as `homelab-automation`, a Super-Admin whose
   password the role generates once into `/etc/glpi-homelab`, at
   `https://127.0.0.1/apirest.php`. Two locks keep it local: nginx admits
   `/apirest.php` however it is spelt from 127.0.0.1 and ::1 only, and GLPI's
   only API client is "full access from localhost". It has to be HTTPS: GLPI's
   session cookies are secure-only, and over plain HTTP the API answers 400. Do not add an API client or open the
   path without replacing that account.

4. **The role's settings are applied by hash, not compared.** `config:set`
   always writes, and the SMTP and IMAP passwords are stored encrypted, so they
   cannot be read back to compare. The role keeps a hash of what it last
   applied in `/etc/glpi-homelab/{settings,collector}.sha256` and applies again
   only when its values change. Delete a hash file to force a reapply.

5. **`/etc/glpi/glpicrypt.key` is the key to every stored password.** Losing it
   loses the SMTP and mail collector passwords, and any LDAP or OAuth secrets
   added later. It is in both backups with the database; restore them together.

6. **Every automatic action runs from the timer** (`glpi_crontasks.mode = 2`).
   GLPI's default runs some on page views, which would leave mail uncollected
   while nobody is logged in. `cron.php` refuses root, so the unit runs as
   `www-data`; a failing run marks it failed, which the `systemd-unit-failed`
   alert sees.

7. **Mail goes through ruby over the tunnel.** Submission on
   `mail.peetvandesande.com:587` and IMAPS on :993, both of which resolve inside
   the lab to ruby's wg0 address, the only place ruby serves them. The mail
   domain `itsm.sogode.com` is ruby's: MX, SPF and DKIM are public records,
   checked by `shared/ruby-mail-domain.sh itsm.sogode.com helpdesk@itsm.sogode.com`
   on ruby.

8. **Only the lab and the VPN can mail the helpdesk.** Mail to
   `helpdesk@itsm.sogode.com` opens a ticket, and AI reads tickets, so ruby's
   public port 25 refuses that address from any other client
   (`ruby/etc/postfix/`, named in `wireguard/ruby/services/etc/postfix/master.cf`).
   Authenticated submission, which ruby serves on the tunnel and to its own
   webmail, is unaffected. The cost: a reply sent from Office 365, such as
   sogode.com's own mail, is refused. Answer in GLPI or from a mailbox on ruby.
   An alias elsewhere on ruby that forwards to the helpdesk would get round
   this, so do not make one.

## The public side

`itsm.sogode.com` resolves three ways, like `git.sogode.com`:

| From | Answer | Path |
|---|---|---|
| The internet | A/AAAA to ruby | ruby's nginx: **403 for everything**, except home and VPN ranges |
| The LAN | glpi (Pythia's split-horizon zone, Delphi's forward and NTA) | direct |
| The VPN | glpi (ruby's and jennie's tunnel BIND, `sogode.com` zone) | over the tunnel |

So the vhost on ruby (`ruby/etc/nginx/sites-available/itsm.sogode.com`) only
ever serves a client in an allowed range that resolved the public answer. It
verifies glpi's lab certificate over wg1. Its one other opening is
`/status.php` for jennie's public addresses, so jennie's prober can prove the
whole path from outside.

**Public DNS**, at sogode.com's provider – an A/AAAA, not a CNAME, because the
name also carries the mail domain:

| Name | Type | Value |
|---|---|---|
| `itsm` | A | `145.239.73.18` |
| `itsm` | AAAA | `2001:41d0:305:2100::1:3a0e` |
| `itsm` | MX | `10 vps-5ca50660.vps.ovh.net.` |
| `itsm` | TXT | `"v=spf1 mx -all"` |
| `mail._domainkey.itsm` | TXT | the DKIM key `shared/ruby-mail-domain.sh` prints |

No DMARC record of its own: sogode.com's `p=reject` applies, and SPF and DKIM
alignment satisfy it. The A/AAAA must exist before `outside.yml` runs for ruby,
or Let's Encrypt cannot issue the certificate.

## Monitoring

- `node` and `alloy` jobs as every enrolled host; nginx logs to the journal,
  so `{host="glpi"}` in Loki has them. GLPI's own logs stay in `/var/log/glpi`.
- The blackbox probe `kind="service", service="glpi"` reads
  `https://itsm.sogode.com/status.php`, which reports the database, the file
  directories, cron and the mail collector, and alerts as `lab-service-unhealthy`
  on any `PROBLEM`.
- Its certificate is probed with the rest (`lab-tls-failing`, `lab-cert-expiring`).
- From outside, jennie probes ruby for `status.php` (`check="itsm.sogode.com"`)
  and asserts the UI answers 403 (`check="itsm-ui-closed"`): a 200 there would
  mean GLPI is public. Both alert as `outside-probe-failing`.

## Building it

The guest came first, in its own merge, because CI runs Ansible before OpenTofu.
In order:

1. The router reservation `BC:24:11:47:4C:50` → 192.168.8.63, by the owner.
2. The guest (`infra/tofu`): Tofu writes talos's deploy key into it at creation,
   with the restrictions `deploy-access.yml` gives it, so apply-on-merge reaches
   it from its first boot.
3. Its host key pinned in `infra/ansible/known_hosts`; the mailbox on ruby; the
   secrets filled and imported, and `deploy-access.yml` run so talos has them –
   from the branch that adds them, since `main` does not list them yet.
4. The service: `FLEET`, DNS, the role, monitoring – one merge, applied by the
   runner in the order enrol, fleet, dns, monitoring, apps.
5. **`ca.yml` by a person, then a re-run of that merge's job.** talos may mint
   a new host only its `.home` name and lab addresses; `itsm.sogode.com` is
   allowed once `ca.yml` has put glpi and its `FLEET` names on pistis's lists.
   The first apply was refused for exactly that on 12 November 2026. Running
   `ca.yml` from the branch before merging avoids the re-run.
6. `offsite.yml --limit glpi`, by a person.
7. The public side: the DNS records above, then `outside.yml` for jennie and
   ruby, by a person.

## Cost

Planning and deploying GLPI – PRs #48 to #56, guest to public side, on
12 November 2026 – cost **$22.13** in one Claude Code session, as `/cost`
reported it at the end:

| | |
|---|---|
| Total cost | $22.13 |
| API time | 41 min 33 s |
| Wall-clock time | 6 h 27 min 10 s |
| Code changes | 800 lines added, 4 removed |
| claude-opus-5-5 | 5.4k input, 194.2k output, 72.0M cache read, 477.5k cache write – $22.13 |
| claude-haiku-5-5 | 17.0k input, 5.3k output – $0.0044 |
| Prompt cache | 290 requests, 99% of input tokens from cache |
