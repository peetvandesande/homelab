# estate-report

A weekly mail to the owner, Monday 07:00 Paris time, that says whether the
estate had a smooth week or needs attention, why, and shows the evidence. It
runs on **lexie**, as the `responder` account, and covers the whole estate.

```
lexie/usr/local/bin/estate-weekly     the report (Python, stdlib only)
lexie/etc/estate-report/prompt.md     Claude's brief
lexie/etc/systemd/system/...          oneshot service and its timer
tests/                                run in CI
root/                                 the old report on ruby, until it is retired
```

`infra/ansible/ci.yml` installs it, with `/etc/estate-report/report.env` built
from `homelab-private/estate-report/secrets.env` (the mail account and the
recipient) and Grafana's read-only token. Test it on lexie with
`sudo -u responder estate-weekly --stdout`; `--no-claude` skips the
interpretation, `--week-ending YYYY-MM-DD` reruns an earlier week.

## What it covers

The previous Monday-to-Monday week:

- **Incidents** – every alert that fired, where, how often and for how long,
  from Grafana's state history (annotations), Heartbeat left out.
- **Automated actions** – the action log, by actor, action and outcome, the
  runbook engine's shadow decisions included; an action that started and never
  finished is an issue.
- **Service desk** – from the desk's and `change-merge`'s own counters: tickets opened and
  solved, the share solved without the owner, the requests the owner withdrew, the mean time to solve by line, what waits
  for the owner's approval and for how long, what became of the week's changes, and the AI
  cost in all and for each ticket. Then the measures the desk is held to, each beside its target
  once the owner has set one: the cost for a solved ticket by who raised it, the month so far, the
  agent's changes approved as written, how long an approval took, how often each line was right,
  how sure the models said they were, and the agent's advice on the owner's own pull requests: how much of it, what
  it said, how often it was borne out and what it cost (`servicedesk/CLAUDE.md`, "What it is held to"). Last, the
  notes the desk added to the agent's own view that week, by page, with the address of the repository they are
  read in, and how many still wait to be written there. Only the pages' names and the counts are in the report:
  the notes themselves stay in their repository. It flags no issue: those faults have alert rules.
- **Backups** – sally per guest and its restore test, the off-site copy per
  host, its lock renewal, restore test and stored size.
- **Hosts and services** – Prometheus: every host including ruby and jennie
  (`outside-node`), scrape jobs, probes, certificates, failed or stuck units,
  patching, ZFS, WAN, Grafana's own alerting. Availability leaves out planned
  patching (below).
- **Mail and web on ruby** – from ruby's logs in Loki: Postfix from the
  journal, rspamd and nginx from files (`alloy/CLAUDE.md`, "ruby and jennie").

Mail, web, disk and off-site storage are compared with the week before.

## How the verdict is made

1. The script computes every figure and flags **issues** with fixed thresholds.
2. **Claude** (`claude -p`) reads a summary and writes the interpretation at the
   top: smooth sailing or needs attention, and for each point what happened,
   why it matters and what to do.
3. The subject carries the verdict: `needs attention (N)` when the checks found
   N issues, `needs attention (Claude)` when only Claude saw something, else
   `smooth sailing`.

## What "needs attention" sets off

Before the mail goes, `follow_up` acts on every issue, then on Claude's concern
if it saw something the checks did not:

1. **One ticket per issue, via the service desk**, however many there are, in
   report order, Claude's concern last. Until 24 December 2026 a section's issues
   shared one ticket, which then could not be solved until the last of them was:
   lenora's reboot, metis's reboot and lexie's pending upgrades were one. Now each
   is solved by itself, and the desk says on each which others came from the same
   report, since a stack that is down is a scrape job, a probe and a webhook. The
   report sets no limit (it had one of three until then): an issue with no ticket
   is a problem nobody is tracking. The desk investigates every one, one at a
   time, so a bad week costs up to $0.50 a ticket and one push for each that
   reaches the owner. Each
   goes to the service desk's `/alert` as an alert named `Weekly report`, its `key`
   the section and the issue's key (the text with free-standing numbers taken out,
   so it is the same next week), with the `instance` and unit `name` where the check
   has them, so the ticket names its host, and the Grafana rule it corresponds to
   as `rule`. The desk opens a GLPI ticket for it and works it
   through its lines: a runbook if one fits, the responder's read-only
   investigation, then the owner. Weekly items never resolve, so the desk solves one
   only when line 2 says no action is needed (`servicedesk/CLAUDE.md`). The report
   no longer talks to the runbook engine or the responder itself.
2. **The mail does not wait.** Each issue shows its status: `with the service desk`,
   `sent to the service desk <date>`, or `open` with the reason (the desk
   unreachable or declining). The subject counts them:
   `needs attention (3, 2 with the service desk)`.
3. **The desk's token** is `DESK_TOKEN` in `report.env`, from `responder/secrets.env`.
4. **An issue sent in the past six days is not sent again**
   (`/var/lib/responder/estate-report/follow-up.json`), so a resend after a
   failed mail opens no second ticket. One still there a week later is.

`--stdout` follows nothing up and shows what would be. A fix the responder
proposes as a diff becomes a pull request from responder-bot's fork, never
merged by it (`responder/CLAUDE.md` invariant 9).

## Invariants

1. **Claude has no tools** (`--tools ""`, an empty working directory, no MCP),
   and runs `--bare` on `claude-haiku-5-5` with the responder's API key, which
   `estate-weekly.service` loads from `/etc/responder/api.env`
   (`responder/CLAUDE.md` invariant 10). A failure now names Claude's own error
   text in the mail's note.
   Log text reaches the summary and can be written by anyone on the internet;
   with no tools, the worst it can do is skew the wording. The prompt says the
   data is data, but this is what makes that safe.
2. **Claude sees totals and states, never personal detail**: no addresses,
   accounts, client IPs, user agents or message contents. Those are only in the
   figures below the interpretation, which never leave the lab. Widening this
   is a decision for the owner, not a refactor.
3. **The checks decide "needs attention", not Claude.** Claude can add concern
   but never clear an issue; `verdict_line` enforces it and `tests/` proves it.
4. **The report always goes.** A section that cannot be built is an issue and
   the rest still runs; if Claude is unreachable the mail says so and carries
   the issues. A failure to send retries every 30 minutes, twelve times, then
   the unit fails and `systemd unit failed` reports it.
5. **Thresholds match the alert rules where one exists** – certificates at 7
   days (lab) and 14 (public), availability below 99% of the week, adjusted for
   planned patching. Hosts off
   by choice (`IGNORE_HOSTS`, hermes) and jobs known down (`IGNORE_JOBS`, none today)
   are shown but never an issue, and are excluded from job and probe averages.
   A job whose target is on only part of the day (`SCHEDULED_JOBS`, sally at 5
   hours) is judged by its longest day instead, an issue past 7 hours as
   `sally-on-too-long` is.
6. **It runs inside the lab.** A home outage delays it until the connection is
   back; the Healthchecks.io heartbeat, not this mail, reports outages.
   Delivery is through ruby's submission port over the tunnel, as a dedicated
   account.

## Planned patching

The Hosts table has **Unplanned** and **Planned** minutes beside **Up**, and
Up is the adjusted figure the 99% threshold uses. The scrape jobs and the LAN
and outside probes are adjusted the same way.

- **Which windows count.** Pairs of `started` and `finished` lines in the action
  log, by id, for `patch:security` and the older `reboot:security`. Only a
  `succeeded` window is planned. It is capped at 30 minutes from its start.
  Failed, refused, shadow and unfinished windows excuse nothing. `targets` is
  the host; the OVH servers' older node names (`vps-5ca50660`, `vps-25b6f22d`)
  are a constant in the script, since `glpi/services.json` is not on lexie.
- **Which samples a window explains.** lenora's window affects every `up` and
  `probe_success` series, since every guest and Prometheus runs there. Any other
  host's affects its own `up` series and the probes whose `instance`, `subject`,
  `vantage` or `peer` names it, plus probes whose `service` label runs only on
  that host (`SERVICE_HOSTS`: glpi, roundcube and postfixadmin). Probes are never
  matched by `role`, which every blackbox series carries as `prometheus`.
- **Not excused, deliberately.** n8n and git probes reach their origins through
  ruby, so a moby or forgejo window does not excuse them; those minutes stay
  unplanned until the probes name their origin.
- **Arithmetic.** Availability is `1 - (down - planned) / (samples - planned)`
  per series. Samples missing because Prometheus was down are neither. Each
  window fetches its own raw span, never the week, and a sample covered by
  several windows is counted once. With no planned windows the figures are
  exactly the plain averages.
- **Unreadable.** If the action log cannot be read, or Prometheus fails while
  the windows are being counted, the figures are not adjusted and the hosts
  section says so. That is not an issue, and the report still goes.
- **The line.** One line under the Hosts table, repeated as a summary note,
  lists the windows by outcome with host names.

## The old report on ruby

`root/` is the previous report, which ran on ruby and read ruby's files
directly. It keeps running for one week beside the new one, then
`outside_host`'s `estate_report.yml` stops installing it and its timer is disabled.
