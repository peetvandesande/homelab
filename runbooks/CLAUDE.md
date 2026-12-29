# Runbooks

Exact-match rules that decide what an alert runs, with no LLM involved, so they work
with the internet down. The engine runs on **lexie** as its own `runbook` account and
listens on `:9096`. Grafana called it directly until December 2026; now the service desk
(`servicedesk/CLAUDE.md`) asks it for one rule: line 1 by the rule matching the alert, or
by a runbook its model picked from `GET /runbooks`, and line 2 by one the responder named.
The desk sends `/run` with line `rule`, `1` or `2`, and runs a given runbook once per ticket.
Each run that acted is then a standard change in GLPI, tied to its ticket (`servicedesk/CLAUDE.md`,
"Runbooks under changes"). `root/` mirrors lexie's filesystem and
`infra/ansible/ci.yml` deploys it; the host side is `fleet.yml`'s `runbook_target`
role. `scripts/verify.sh` checks it.

**Every rule went live on 16 December 2026.** The owner decided that all of the listed
runbooks act from day one, which overrides the repo's usual shadow-first, one-at-a-time
rule (`infra/README.md`, task 16). Shadow stays as the way to switch one off.

## What it serves

All with `Authorization: Bearer <RUNBOOK_TOKEN>`, over the lab certificate.

- `POST /alert` – Grafana's webhook. Matches are queued and handled in the background.
- `POST /run` – JSON `{"rule","host","unit","ticket","line"}`, and `"change"` for a rule
  that waits for an approval (for any other rule a change is only named in the action log's trigger:
  the desk sends one when a person asked for the run and the owner approved it there); `line` is `rule`, `1` or
  `2`, and `ticket` and `change` digits or empty. It is checked against `rules.toml` by the same code
  as an alert, queued behind whatever is running, and answers
  `{"outcome": "succeeded|failed|refused|shadow", "detail", "id"}`. Malformed requests
  get 400; an unlisted rule, host or unit is a `refused` outcome, recorded. A rule with
  one fixed target may be asked for with host and unit empty. If the start line cannot
  be written the answer is 503 and nothing ran.
- `GET /runbooks` – every rule: name, alert, runbook, mode, hosts, units and a one-line
  `description`, so the service desk can offer them to an AI; for a rule that waits for an
  approval also its `impact`, `backout` and `checks`, for the change that asks.

## Invariants

1. **A rule acts only if it is `live`, or approved, and the target is on its list, and the
   action log comes first.** `mode` is `shadow`, `live` or `approval` ("Rules that wait for an
   approval" below). Live writes the log's `start` line, runs
   the runbook over SSH, then writes `end` with `succeeded` or `failed` and a short
   detail; if `start` cannot be written, nothing runs. The engine's account has a key but
   no sudo anywhere. What it can do on a host is what that host's forced command and
   sudoers allow (below), which come from the same `rules.toml`.
2. **Alert and request text is untrusted.** Log lines reach labels, so a label is only
   ever compared against `rules.toml`. The SSH command is built from the rule's own
   strings, by argv with no shell, and anything that did not match is cleaned before
   being written down. Output from the target is untrusted too: only a cleaned, capped
   tail reaches the detail.
3. **A host or unit not listed is refused.** It is recorded as `refused`, which shows
   what a rule's allowlist is missing.
4. **Each rule's `alert` is the exact Grafana title.** Renaming an alert silently
   disconnects its rule.
5. **One runbook at a time overall**, from a queue of 16, whichever way it was asked
   for, with a ten-minute timeout on the SSH call.
6. **Limits.** An alert is handled once per hour per rule, target and fingerprint (the
   cooldown, alerts only). Any one runbook on one host and unit runs at most **three
   times in 24 hours**, `/run` and alerts together, counted when it starts so failures
   count; the next is `refused` with the reason. `noop` is exempt. The count is
   `/var/lib/runbook/runs.json`.
7. **Never on pistis, lenora, ruby or jennie.** The `runbook_target` role asserts it.

## Rules that wait for an approval

`mode = "approval"` is for what should not run unasked (decided 25 December 2026). Such a rule
has no `alert` and is matched by none; it says what it risks in `impact`, `backout` and
`checks`, one line each. It runs through `/run` with the number of a change in GLPI, and only
if **the engine itself** reads there, with a login of its own copy, that all of this holds:

- the change is open, and its description **begins with exactly this run**:
  `Runbook: <rule> on <host> (<unit>).`, the unit left out where the rule takes none;
- every approval on it is accepted and GLPI's own verdict agrees;
- one of them was **asked of the owner by name and answered by them**, within the last 24 hours;
- the change has not been used for a run before. It is marked used before the run starts, so
  one approval is one run, however that run ends.

Anything else is `refused`, with the reason in the action log: no change named, GLPI unreachable,
a change that begins with another run. The rule's own allowlist and the daily limit apply as for
any rule, and a refusal by the limit does not spend the approval. The service desk talks to
models, so its word for an approval is never taken: it only passes the number on.

What this does not stop: the desk's account can edit a change, so it could rewrite an approved
change to begin with another run on this list. The list bounds that – nothing off it runs – and
GLPI's history shows the edit. A live rule needs no approval at all, so this is the stricter gate.

`reboot-guest` is the second: a reboot of one of the eleven containers the runner reaches
(the DNS stack, monitoring, the media servers, moby, forgejo, glpi). Not lexie, where the engine
and the desk run, nor talos or metis, nor the four of invariant 7. A reboot is only ever an
approval rule: `validate` refuses one in any other mode. The guest's forced command only
**schedules** it, five seconds on, so the call returns; the engine asked the guest for its start
marker first (`booted`: its boot id and when its first process began), and then asks every ten
seconds until it answers with another. That is `succeeded`. No other answer in four minutes is
`failed`, as is a guest that cannot name its start beforehand, which is then not rebooted at all.
The service desk pauses the guest's alerts around the run (`servicedesk/CLAUDE.md`, "A runbook that
waits for your approval"). Not yet seen on a real guest when this was written: that a container's
boot id is new after a reboot from inside. If it were not, a reboot that worked would be reported
failed, never the other way round.

`restart-core-unit` is the first: the daemon each core service is (dnsdist, the recursor and
PowerDNS, Prometheus, Grafana, Loki, Forgejo, GLPI's nginx and PHP, Docker on moby). None of
those is on the list a failed unit is restarted from by itself, and a test keeps it so. The
hosts grant such a rule what they grant a live one, since the engine must be able to carry it
out. **Line 2 of the service desk asks for it**: it proposes the rule, the desk opens the change
that begins with the run and asks the owner, and on the approval passes the change's number to
`/run` (`servicedesk/CLAUDE.md`, "A runbook that waits for your approval"). Line 1 is never
offered such a rule.

The login is `/etc/runbook/glpi.json` (root, 0600; systemd hands it over): GLPI's address, the
`service-desk` account's login and the owner's id, cut from the file the `glpi` role writes.
That account can ask for an approval and cannot answer one. Without the file, or with GLPI
down, every such rule is refused and every other rule runs as before.

## The host side

`runbook_target` (`infra/ansible/roles/runbook_target`, in `fleet.yml`) runs on exactly
the hosts a live rule names, or one that waits for an approval, and nowhere else. Hosts and units are derived from
`rules.toml` by `infra/ansible/filter_plugins/runbook_rules.py`, so there is one list.
On each:

- **A login named `runbook-run`**, not `runbook`: on lexie `runbook` is the engine's own
  account with a home it writes to, and one name everywhere keeps the engine's code and
  the role the same. System account, password `*`, shell `/bin/sh` (a forced command
  needs one), home `/var/lib/homelab-runbook` owned by root.
- **One key, in a root-owned `authorized_keys` the account cannot write**:
  `restrict,from="<lexie>",command="/usr/local/bin/homelab-runbook" <key>`. The key is
  `runbooks/runbook.pub`, the public half of the one `ci.yml` generates on lexie; until
  that file exists the role skips with a message.
- **`homelab-runbook`**, the forced command: reads `SSH_ORIGINAL_COMMAND`, full-matches
  `restart-unit <unit>`, `rerun-job <unit>`, `restart-services`, `free-disk`, `noop`, or
  `reboot` and `booted` where a reboot rule names the host,
  requires it in `/etc/homelab-runbook/allowed`, and runs a fixed `sudo -n` argv. Anything
  else exits 2, `refused`. `restart-unit` and `rerun-job` wait and exit non-zero if the
  unit is failed afterwards.
- **`/etc/sudoers.d/homelab-runbook`**, checked with `visudo -cf`: exact commands, no
  wildcards – `systemd-run --on-active=5 systemctl reboot` where a reboot rule names the host,
  `systemctl reset-failed <unit>` with `restart` or `start` for each listed
  unit, since a unit that failed repeatedly will not start until that is cleared, and the
  two root programs with no arguments.
- **`homelab-free-disk`** (`apt-get clean`, journal to 14 days, root use before and
  after – no data) and **`homelab-restart-patched`**: restarts what `needrestart -b`
  lists one by one, waits for each to be active and stops at the first that is not, so a
  broken DNS restart does not roll on. It skips needrestart's own never list
  (`override_rc` in its config, which covers dbus, logind and Docker) and the engine,
  service desk, responder, runner, containerd and networking, and prints what it skipped.
  If that list cannot be read it restarts nothing.

Lexie's own copy is applied by a person (`ci.yml`, then `fleet.yml --limit lexie`); the
rest by the runner on merge.

## Switching one off

Set the rule's `mode = "shadow"` in `root/etc/runbook/rules.toml` and merge. The engine
then records what it would run and does nothing, and at the next `fleet.yml` run the hosts
drop the permission it needed. To stop everything at once, stop `runbook-engine` on
lexie, or remove the key line from `/var/lib/homelab-runbook/.ssh/authorized_keys` on a
host.

## Tests

`python3 -m unittest discover -s runbooks/tests` (in CI) covers the engine and the host
parsers; `Reboot` covers a reboot: back with a new start, never back, the same start, a guest
that cannot say when it started or refuses, and output that tries to pass for a start;
`Approval` covers a rule that waits: the one run an approved change allows, every
way a change is not an approval of it, GLPI unread, and the limit. `tests/docker-host.sh` applies the real role to a throwaway `rb-dev-moby`
container and drives sshd, sudoers and both root programs; it needs docker and the
network, so it is run by hand.

## Restarting patched services

`restart-patched-services` answers "Patched but not running the patch", which fires
when a host has run for a week on libraries apt has since replaced (`apt/CLAUDE.md`
invariant 4). Its runbook, `restart-services`, restarts what `needrestart -b`
lists on that host. Restarts are staggered because the worker takes one alert at a
time, so themis, delphi and pythia are never down together. pistis, lenora, ruby and
jennie are not on its list: a restart there stays with a person, and a `refused`
record each time the alert fires shows it is waiting.

Results are in the action log, on the `homelab-actions` dashboard: look for `succeeded`,
`failed` and `refused`. The token is `RUNBOOK_TOKEN` in `responder/secrets.env`, which is where
the `grafana` role already reads the responder's.
