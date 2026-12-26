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
- `POST /run` – JSON `{"rule","host","unit","ticket","line"}`; `line` is `rule`, `1` or
  `2`, and `ticket` digits or empty. It is checked against `rules.toml` by the same code
  as an alert, queued behind whatever is running, and answers
  `{"outcome": "succeeded|failed|refused|shadow", "detail", "id"}`. Malformed requests
  get 400; an unlisted rule, host or unit is a `refused` outcome, recorded. A rule with
  one fixed target may be asked for with host and unit empty. If the start line cannot
  be written the answer is 503 and nothing ran.
- `GET /runbooks` – every rule: name, alert, runbook, mode, hosts, units and a one-line
  `description`, so the service desk can offer them to an AI.

## Invariants

1. **A rule acts only if it is `live` and the target is on its list, and the action log
   comes first.** `mode` is `shadow` or `live`. Live writes the log's `start` line, runs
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

## The host side

`runbook_target` (`infra/ansible/roles/runbook_target`, in `fleet.yml`) runs on exactly
the hosts a live rule names, and nowhere else. Hosts and units are derived from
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
  `restart-unit <unit>`, `rerun-job <unit>`, `restart-services`, `free-disk` or `noop`,
  requires it in `/etc/homelab-runbook/allowed`, and runs a fixed `sudo -n` argv. Anything
  else exits 2, `refused`. `restart-unit` and `rerun-job` wait and exit non-zero if the
  unit is failed afterwards.
- **`/etc/sudoers.d/homelab-runbook`**, checked with `visudo -cf`: exact commands, no
  wildcards – `systemctl reset-failed <unit>` with `restart` or `start` for each listed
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
parsers. `tests/docker-host.sh` applies the real role to a throwaway `rb-dev-moby`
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
