# Service desk

A program on **lexie**, as its own `service-desk` account on `:9097`, that turns every
Grafana alert into a GLPI ticket and works it through three lines: an exact runbook or a
small model (line 1), the responder's investigation (line 2), then the owner (line 3).
GLPI is the record people see; the program holds only fingerprints, ticket ids, attempts
and the spool. `root/` mirrors lexie's filesystem, `infra/ansible/roles/servicedesk`
installs it from `ci.yml` (a person runs `ci.yml --limit lexie`), `scripts/verify.sh`
checks it live, and `tests/` run in CI.

**Status.** This is the program alone. Grafana's routes and the Home Assistant automation
are unchanged, so nothing sends it alerts yet except the weekly report; a later PR switches
Grafana over. Until then `scripts/verify.sh` is the way to see it work.

## What it serves

TLS off the lab certificate and `Authorization: Bearer <DESK_TOKEN>` for both:

- `POST /alert` – Grafana's webhook payload, firing and resolved, plus the weekly
  report's `Weekly report` alerts. Answers 202 with `{"queued": n}` after writing the
  alerts to the spool; nothing is decided on the request. An alert labelled
  `heartbeat=true` becomes no ticket: the desk answers it with a check-in (below).
- `GET /health` – 200 while the three worker threads (intake, line 1, line 2) are alive.

## From alert to ticket

Each firing alert goes through these in order:

1. its fingerprint is on an open ticket: at most one followup an hour, otherwise noted;
2. it was solved in the last 24 hours: reopen that ticket and start it **one line higher**
   than where it was solved;
3. the same alert title opened a ticket in the last 10 minutes: join it;
4. its service or host depends (`depends_on`, `hosts`, `runs_on` in `glpi/services.json`,
   transitively) on a host with an open "Host down" ticket, or on a service whose open
   ticket is critical, opened in the last 10 minutes: join it;
5. else a new ticket after a **2-minute settle**. If everything on it resolves meanwhile it
   is created and solved as "cleared by itself", with no AI.

Joining adds a followup naming the alert, and a burst of joins inside a minute is one
followup. The ticket is titled `<alert title> – <host or service>`, carries `Service:` and
`Host:` lines (a GLPI rule links the appliance by the first), the external id
`grafana:<fingerprint>`, request type Monitoring, a category from `/etc/service-desk/alerts.json`
(Monitoring when an alert is missing; `tests/test_alerts.py` fails when a Grafana rule is),
and an SLA and urgency from the alert's severity and the service's criticality: critical ->
Critical; warning on a critical service -> High, on a high one -> Medium, else Low.

## The lines

The group on the ticket shows the line; each step adds a followup in plain English, and the
AI's notes are private.

1. **Rule, else AI.** For **every firing alert on the ticket** (one alert can be firing for a
   dozen hosts on one ticket) a runbook on the engine whose `alert` is its title and whose hosts
   or units cover that alert's target runs at once, one after another (`POST /run`, line
   `rule`), each target once per ticket and carrying on past a failed one. Then it waits once,
   counted from the last run. If a run failed, or a firing alert had no covered target, the
   ticket goes to line 2 after the wait with a note saying which; an alert that joins during
   the wait brings the ticket back for its own target without rerunning the others. Otherwise one direct call
   to the Anthropic Messages API (`claude-haiku-5-5`, no tools, structured output) with the
   alert as fenced data, the runbooks allowed on **this ticket's own host only**, up to five
   past solutions of the same title and the last 30 journal lines from Loki. It answers
   `run_runbook`, `escalate` or `no_action`; `no_action` is honoured only if the alert has
   resolved. Anything unexpected – a refusal, `max_tokens`, an HTTP error, an unknown
   runbook – is an escalation with a note. 429, 5xx and network errors retry for an hour first.
   After a runbook succeeds it waits up to 20 minutes for Grafana's resolve (90 for
   "Patched but not running the patch", whose metric is hourly).
2. **Investigate.** `POST /investigate` on the responder with the ticket text, line 1's notes
   and the engine's full runbook list; at most `DESK_INVESTIGATIONS_PER_DAY` (6) a day, beyond
   which the ticket goes to line 3 with a note. If the responder names a runbook the engine
   runs it as line `2`, with the same wait. Otherwise its finding goes on the ticket.
3. **The owner.** Group `Line 3 – Owner` and user `peet`, the AI groups removed, a followup a
   person can act on (what is wrong, evidence, what was tried, what next), and **one** push to
   the phone through Home Assistant's Grafana webhook, titled `🔧 <ticket title>`, ending with
   the ticket's address.

An unreachable engine or responder moves the ticket up a line with a note. A runbook runs
once per ticket.

## Invariants

1. **Alert, ticket and log text is untrusted.** It is HTML-escaped before it reaches GLPI and
   fenced as data for the models, with any ``` in it replaced so it cannot close the fence. A
   host is only ever a name `glpi/services.json` lists (the `host` label, then the instance's
   hostname, then `role`). A model cannot name a host: line 1 always runs on the
   ticket's own host and may choose only among the runbooks and units offered for it, and
   anything outside that is an escalation; line 2's runbook must be on the engine's list for
   that target, and the engine's allowlist is the gate behind it. `tests/` holds the
   injection case.
2. **Solved needs proof.** An alert ticket is solved only when every fingerprint on it has
   resolved. A firing alert not repeated for 9 hours (Grafana repeats every 4) counts as
   resolved. A resolve while on line 3 adds a followup and solves unless the owner has
   written on the ticket or set it pending. `Weekly report` alerts never resolve: line 2's
   no-action verdict solves them, anything else goes to line 3.
3. **A ticket nobody raised from an alert is never solved by the program.** The desk polls
   GLPI every minute for new tickets that are not its own (mailed or hand-opened), runs line 1
   (a category and a summary, no runbook), line 2, and always ends on line 3 with the
   findings. If the owner assigns any ticket to the Line 1 or Line 2 group it runs that line;
   a ticket with `peet` already assigned is left alone unless they do. Tickets that were open
   when the desk first started are not taken up.
4. **Nothing is lost quietly.** An event the desk fails to file is kept and retried, and pushed
   to the phone on the third failure. A ticket creation GLPI refuses is never dropped: the third
   refusal is pushed whatever the severity, then it is retried hourly, and a login GLPI refuses
   counts as an outage rather than as that ticket's fault. A hand-opened ticket whose adoption
   fails holds the poll back so it is tried again.

   **Losing the database costs duplicates, never tickets.** Every decision is made on the
   database and every write to GLPI goes through its outbox, so an outage delays tickets and
   loses nothing; a ticket is looked up by `external_id` before it is created (the API does not
   keep it unique, and `status` must be filtered as `status.id`).
5. **GLPI down is survivable.** Alerts stay in the spool, writes retry with backoff, exact
   rules still run, and a warning that has no ticket yet is pushed directly with "no ticket
   yet". A critical is not: Grafana pushes those itself.
6. **One bad ticket never stops a line.** Each line is its own thread, so a ten-minute
   investigation does not hold up line 1; an exception moves that ticket up and carries on.
7. **No privilege.** The account has no SSH key and no sudo; the engine does the acting. Its
   secrets are in `/etc/service-desk/service-desk.env` and GLPI's login in
   `/etc/service-desk/glpi.json`, both root-only, the latter handed over by systemd's
   `LoadCredential`.

## Metrics

`/var/lib/service-desk-metrics/service-desk.prom`, linked into node-exporter's textfile
directory: tickets opened, open by line, solved by line and outcome, escalations by reason,
AI cost by line, `service_desk_l1_consecutive_failures`, the spool size, the last GLPI
success and the file's own timestamp. `grafana/` alerts on the desk not working (critical)
and the model failing (warning); neither goes through the desk.

## The check-in

Grafana's heartbeat rule fires every 5 minutes for as long as home is healthy. A copy of it
reaches the desk, and for each one the desk posts `{"service_desk": "alive"}` to Home
Assistant's Grafana webhook. Home Assistant keeps ordinary warnings off the phone only while
the last check-in is under 15 minutes old, because only then is it proved that alerts travel
from Grafana through the desk and out again. If Grafana is not routed here, the desk is
stopped or its intake hangs, the check-ins stop and warnings reach the phone directly.
Criticals always do.

## Switching it off

Stop `service-desk` on lexie: within 15 minutes Home Assistant pushes warnings itself again,
and GLPI keeps what was made. To stop only the AI, empty `L1_API_KEY` in the env file – line 1
then escalates every ticket without a rule – and to stop only line 2 set
`DESK_INVESTIGATIONS_PER_DAY=0`. Both need `ci.yml` or an edit and a restart by a person.

## Testing

`python3 -m unittest discover -s servicedesk/tests` (in CI): the grouping rules, the settle,
reopening, every path through the lines, enum casing, a refusal and a 429, the daily cap, proof
of resolve, injection, HTML escaping, GLPI down then up, a restart in mid-ticket, hand-opened
tickets and the owner's reassignments, against local servers standing in for GLPI, the engine,
the responder, Anthropic and Home Assistant, with a clock the tests move.
`scripts/verify.sh` runs synthetic alerts against the live desk; `--full` adds one that spends
money, because it reaches the models.

`tests/real_glpi.py` walks the real `Desk` through a real GLPI 11.0.13 built by the `glpi` role in a
container (its header says how); it is run by hand, never in CI, and Anthropic is not called.
What it found is in `FakeGlpi`: the timeline lists `{"type", "item": {..., "user": {"id", "name"}}}`
(so "has the owner written" is decided by the author's name, not by counting), adding a team member
twice is a 400, a token GLPI no longer accepts is a 400 `Invalid OAuth token`, and a wrong
password is a 400 `invalid_grant`.
