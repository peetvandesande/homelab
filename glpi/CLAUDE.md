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
/etc/glpi-homelab/               generated passwords, OAuth client secrets, the classic API's app token, service-desk.json, applied-settings hashes
/var/backups/glpi/               the database as it was before the service desk change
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
`enabled_inventory` (`glpi_checked_settings`); the rest of Administration >
Inventory is the UI's.

**Configuration through the UI is fine** for everything the role does not set.
It owns the settings in `glpi_settings` (URL, notification addresses, SMTP), the
ones it reads back and corrects in `glpi_checked_settings` (inventory and the
APIs – a change in the UI to those is undone on the next run), the one mail
collector, and the service desk objects below. A change made in the UI to a hashed
setting or the collector is overwritten only when the role's own values change –
see invariant 4 – and an object the role lists is put back as the list says it
is, field by field, though anything it does not name is left alone.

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

3. **The high-level API (`/api.php`) answers this host and lexie only, and the
   classic API lexie only.** Everything the role
   does through GLPI goes through `/api.php` as `homelab-automation`, a Super-Admin,
   over `https://127.0.0.1`; the alert programs on lexie use it as `service-desk`
   (below). Two locks, both required: nginx admits `/api.php` from 127.0.0.1, ::1
   and lexie's two addresses only, and each OAuth client lists its own addresses
   (`allowed_ips`, compared as exact strings – no clients with an empty list).
   It has to be HTTPS:
   GLPI's session cookies are secure-only. GLPI's own pages never call `/api.php`;
   only its Swagger page (`/api.php/doc`) does, and so works from those hosts only.

   **The classic REST API is on for one thing**: a change's Impacts, Deployment plan,
   Backup plan and Checklist, which the high-level API has no property for
   (`servicedesk/CLAUDE.md`, "The plans of a change"). The owner turned it off in the
   UI on 20 November 2026 and chose on 24 December 2026 to have it back for this,
   for lexie alone. It answers under the same path, as `/api.php/v1`, so nginx's rule
   covers it, and GLPI admits a call by its address and the app token of the client
   that address belongs to: the role keeps one client, `lexie`, with lexie's two
   addresses and a token GLPI made (`ensure.php api-client`,
   `/etc/glpi-homelab/apiclient-lexie.json`), and switches off the client GLPI ships
   for this host, so the role itself cannot use it. The login is `service-desk`'s name
   and password (`enable_api_login_credentials`), whose profile limits it as it does
   in the other API; user tokens are off. Every call is written to
   `/var/log/glpi/api.log`. `/apirest.php`, the classic API's own path, stays behind
   nginx for localhost alone, where no client is active.

   An API client needs a login, and GLPI can only make one in the UI or in PHP,
   so `/opt/glpi/ensure.php` makes the two, with the password grant and the `api`
   scope. It shows a secret once; the role stores it in
   `/etc/glpi-homelab/oauth-<name>.json` and, if that file is lost, gives the
   client a new secret. Add a client only by listing it in `glpi_oauth_clients`.

4. **The role's secret-bearing settings are applied by hash, not compared.**
   `config:set` always writes, and the SMTP and IMAP passwords are stored
   encrypted, so they cannot be read back to compare. The role keeps a hash of
   what it last applied in `/etc/glpi-homelab/{settings,collector}.sha256` and
   applies again only when its values change. Delete a hash file to force a
   reapply. The hash hides a change made in the UI, so settings with nothing
   secret in them are not hashed: the role reads them back and corrects any that
   differ (`glpi_checked_settings`).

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

## The service desk

GLPI is where alerts become tickets. A program on lexie opens and updates them
through the high-level API as `service-desk`; the role only makes what it needs.
All of it is declared in the role's vars and made through the API by
`tasks/hl-ensure.yml` (look up by name, create what is missing, patch what
differs), except what the API cannot reach, which `ensure.php` does: the profile's
rights, the account's profile and groups, the entity's autoclose, and the classic
API's client.

| | |
|---|---|
| Groups | `Line 1 – Triage`, `Line 2 – Investigation` (the `service-desk` account), `Line 3 – Owner` (`peet`) |
| Profile `Service desk` | Central interface. Tickets: create, update (which is also solve), see all, assign; changes: see all, create, update, so the desk can open and close a patching change, and ask for an approval, as `change-merge` does of the owner on a change it opens, which is also the least right that shows it the approvals (it cannot answer one); problems: see all, create, update, for an alert that keeps coming back (`servicedesk/CLAUDE.md`, "Problems"); followups and tasks, public and private; computers, network equipment, appliances and software read-only; knowledge base read; put a service level on a ticket; **nothing** in setup or administration. |
| Account `service-desk` | That profile alone and by default – GLPI's rules add Self-Service to every new account, and `ensure.php` takes it off. Password generated once into `/etc/glpi-homelab/service-desk-password`. |
| Account `homelab-agent` | The planning agent: an account to assign a ticket to, and nothing more. Its password is made at creation and kept nowhere, so nothing logs in as it. Its profile, `Planning agent`, has one right, to be assigned a ticket, in the central interface: that is what puts it in GLPI's list of people a ticket can be given to. The desk on lexie sees the assignment and does the work as `service-desk` – `servicedesk/CLAUDE.md`, "Planning a request". |
| Categories | `Alert` with ten children (Availability, Capacity, Certificates, Backups, DNS, Network, Security and patching, Monitoring, Mail, Application). `Standard change` (changes only) with three children, `Security patching`, `Routine repository change` and `Runbook action`, kinds the owner has pre-approved, so a change in either needs no approval step. The owner's own categories are not touched. |
| Request type | `Monitoring` |
| SLM `Lab` | Time to resolve: Critical 4 h, High 24 h, Medium 3 days, Low 14 days. The service desk may put one on a ticket (without that right the API accepts the field and ignores it). |
| Entity | A solved ticket closes itself after 7 days. |

`/etc/glpi-homelab/service-desk.json` (root, 0600) is what the lexie side reads:
the URL, the client id and secret, the account's login, the classic API's address
and app token (`classic_url`, `classic_app_token`), and the ids of the
groups (`line1`..`line3`), the categories (by name, plus `category_alert`, `change_category`, `pull_category` and `runbook_category`), the
SLAs (by name), the request type, the owner's user and the planning agent's (`agent_user`). It is rewritten when an id
changes, so it never needs reading from GLPI at run time.

**Mail.** The owner is mailed only when a ticket is assigned to them or to
`Line 3 – Owner`: the `New user in assignees` and `New group in assignees`
notifications, whose recipients are the assignee and the members of the assigned
group. That needs an address on the owner's account, which they set themselves in
GLPI's preferences: this repository is public, so the role does not hold it.
Without one GLPI mails them nothing. Every ticket event also had GLPI's
"Administrator" as a recipient, which is `admin_email`, the helpdesk mailbox the
collector reads: a copy of every new ticket, followup and solution landed there,
and GLPI's own mail came back through the collector (it refuses it, but only
after fetching it). The role deletes that recipient from the events in
`glpi_admin_mail_events`, for tickets and for changes (the desk opens and closes a
change every night, and its mail would come back through the collector too).
Requesters and observers (the people who write in) are still told. The helpdesk mailbox therefore no longer sees notifications, only
the mail people send it.

**The API cannot link an asset to a ticket** (GLPI 11.0.13, API 2.3 has a schema
for it, `Ticket_Item`, but no route), so a program that opens a ticket names the
service instead: see "Services", which turns that line into a link.

## Services

`glpi/services.json` is the lab's one list of hosts and services – the same file
the tests check against `FLEET` and Prometheus. The role (`tasks/services.yml`)
turns it into GLPI objects on every apply, and `infra/scripts/apply.sh` runs
`apps.yml` when the file changes.

**To add a service**, add an entry to `services` (its `key`, a unique `name`,
`type`, `criticality`, `summary`, `hosts`, `depends_on`, `docs`; `url` if it has
one), and a host to `hosts` if it is new. A host is `name`, optionally
`inventory_name` (what the agent calls it, as for ruby and jennie), `runs_on`
(the host it is a guest of) and `manual` (`Computer` or `NetworkEquipment`) for
what no agent reports. `python3 -m unittest discover -s glpi/tests` checks it. A
name may not contain a newline, `<`, `>`, `&` or `"`, and must be unique: the
ticket and change rules below read it out of text.

**What the role owns**, and what it leaves alone:

| Object | Rule |
|---|---|
| Appliance types | One per `type`. |
| Appliances | One per service, found by `external_id` = `key`, so renaming a service renames its appliance. Name, type, comment (summary, criticality, URL, docs), visible to the helpdesk (the ticket rule needs that), technician group `Line 3 – Owner`. A service dropped from the list keeps its appliance: delete it in the UI. |
| Hosts | Looked up by `inventory_name`, else `name`, in computers and then network equipment. One that is `manual` and absent is made, with a comment saying the role did. One that is not manual and absent is only reported (a debug line naming it) and linked on a later run. The role never changes or deletes an asset. |
| Links | Appliance to host, through the API. Added when missing, removed when a service no longer lists the host – but only a link to a host the list names; a link a person made to anything else stays. |
| Impact relations | `depends_on`: the dependency impacts the service. A host impacts each service it hosts. `runs_on`: the hypervisor impacts the guest. Both ends must be objects the role manages; any other relation is left alone, and one between two managed objects that the list no longer implies is removed. |
| Ticket and change rules | `Service from the alert text`, below. |

Impact relations go through `ensure.php impact`, not SQL: the API has no route
for them, and `ImpactRelation` checks both ends exist and are of an enabled
itemtype (GLPI's graph skips a disabled one, so a raw row would silently not
show). The graph reads `glpi_impactrelations` alone; `glpi_impactitems` holds
only the editor's layout and GLPI creates a row when someone opens an item's
graph, so the role writes none.

**The ticket rule** (a `RuleTicket`, on creation) matches a `Service: <name>`
line in the ticket's content and runs `assign_appliance` with `regex_result`, so
the appliance of that exact name (case-insensitive) is linked to the ticket. The
**change rule** (a `RuleChange`, on creation) does the same for a change. The role
keeps both in `glpi_service_rules`, one rule per collection, and `tasks/service-rule.yml`
makes each. GLPI 11.0.13's source has both collections, the `content` criterion and
`assign_appliance` for changes as for tickets.

The line works as plain text, as HTML (`<p>Service: DNS</p>`) and as GLPI's escaped
HTML (`&lt;p&gt;Service: DNS&lt;/p&gt;`): the name ends at a newline, `<` or `&`,
which is why names may not contain them. A ticket with no such line, or naming
no appliance, is untouched, and the same is true of a change. `service-desk` opens
the ticket and the rule links it; the account needs no right on appliances beyond reading them.

**If the agent reports a hand-made host.** GLPI matches an inventory to an
asset by its import rules (`resources/Rules/RuleImportAsset.xml`), in ranking
order. For a computer: serial + UUID, then serial, then **name** ("Computer
update (by name)", rank 17), and only then "import (by serial)" (18) and "import
(by name)" (21); the UUID and MAC rules are off by default. So a report with a
name and a serial *or* a UUID, but not both, updates the hand-made asset – it
becomes dynamic and keeps its links. A report with **both** a serial and a UUID
hits "Computer import (by serial + uuid)" (13) before the name rule is tried and
makes a second asset. The role then links the one with `is_dynamic` and says in
the run that the name is there twice; delete the hand-made one in the UI.
Network equipment has no name rule: only serial and MAC.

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
