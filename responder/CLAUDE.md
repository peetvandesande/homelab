# Responder

An AI agent that investigates alerts. Runs on **lexie** (CT 100, 192.168.8.24)
as its own `responder` user. It is second line support: the service desk
(`servicedesk/CLAUDE.md`) hands it a ticket, Claude (`claude -p`) looks into it
**read-only**, and the finding goes back on the ticket. `POST /alert`, which Grafana
called until December 2026 and which pushes to the phone instead, still works but
nothing uses it.

What a run sends to the supplier of the model, and on what terms, is in `infra/README.md`,
"Data and the model". A change to what a run can read changes that table too.

`root/` mirrors lexie's filesystem. `infra/ansible/ci.yml` pushes it,
`fleet.yml`'s `responder_target` role creates the matching unprivileged account on every
fleet host, and `scripts/verify.sh` checks it. `homelab-private/responder/secrets.env` holds
`HA_WEBHOOK_ID` and the generated `RESPONDER_TOKEN`; `infra/ansible/monitoring.yml`
reads the token from there.

## First-time setup

1. Create a key in a capped Console workspace for the responder, put it in
   `homelab-private/servicedesk/secrets.env` as `L2_API_KEY`, and
   `infra/scripts/vault.py import servicedesk/L2_API_KEY`. Then
   `infra/ansible/ci.yml`, which writes it to `/etc/responder/api.env`. There is
   no login to do.
2. Put lexie's `/var/lib/responder/.ssh/id_ed25519.pub` in `responder/responder.pub`, and
   `fleet.yml` lets it SSH to the fleet (journal and adm groups, key accepted from lexie
   only). Until 26 December 2026 a script run by hand did that, so the hosts added after
   its last run – metis, forgejo and glpi – had no account and could not be looked at.
3. `infra/ansible/monitoring.yml` to add the `responder` contact point. Do this
   last: it rewrites the live notification policy.
4. `scripts/verify.sh`.

## `/investigate`, for the service desk

`POST /investigate` with the same token takes `{"ticket","title","text","notes","runbooks"}`, `"related"`, `"owner"`, `"view"` and `"asked"`
and answers `{"verdict","report","runbook","cost","file","proposed","confidence"}` once the
investigation is done. `confidence` is the whole number from 0 to 100 the run wrote on a `CONFIDENCE:`
line beside its verdict, or null if it wrote none; `/plan` and `/implement` answer with it too, and the
desk keeps it to compare with how the ticket ended (`servicedesk/CLAUDE.md`, "What it is held to"). It queues behind alerts in the same single worker and waits in the
request, so the desk's line 2 calls it synchronously. It sends **no push of its own**: the
desk decides what the owner hears. The ticket text is untrusted and fenced like an alert,
and the prompt lists the runbooks offered (the engine's `GET /runbooks`). Claude may end
the report with `RUNBOOK: <rule> <host> [unit]` before the VERDICT line; the program
accepts it only if it names an offered rule and a host (and unit) that rule covers, and
returns it as `runbook`. With `"asked": true` – the desk's word that a person raised the ticket – the
task also says to name a runbook that does what the ticket asks for, fault or none, since naming one
only asks the owner there, whatever its mode; only the literal `true` counts. `"owner"` is what the owner wrote
on the ticket, picked out by the desk by its author: up to six pieces of text, shown in the fenced data under a
heading of their own, with a word in the task that what they say they did is fact and newer than what was
measured before it (ticket 51, 28 December 2026, where a second look put the owner's own clean-up down to
Prometheus). It grants no runbook. `"view"` is the agent's own view as the desk holds it for this ticket: at most two pages,
each by its name (`general.md` or `applications/<key>.md`, nothing else) and its text, cut at 9,000 characters,
shown in the fenced data as notes kept from earlier tickets. `/plan` and `/implement` take it too. The responder
has no key to the repository the pages are kept in and reads none of it for itself: the desk decides which page
a run sees (`servicedesk/CLAUDE.md`, "The agent's own view"). A proposed fix goes to `responder-pr` named `Ticket <n>: <title>`.
A failed run is a 502 with the reason. `servicedesk/CLAUDE.md`.

## `/plan`, for the planning agent

`POST /plan` with the same token takes `{"ticket","title","text","notes"}`, `"related"` and `"view"` – a request
assigned to `homelab-agent` in GLPI, and what has been written on it – and answers once
Claude has written an implementation plan for it: `{"verdict","summary","impact","rollout",
"backout","checklist","files","questions","cost","file"}`. The verdict is `plan`,
`questions` (it cannot plan until the owner answers) or `cannot`; a plan with no deployment
steps is not called one. It is the same run as an investigation – the same account, tool
allowlist, repository copy, queue, $0.50, 25 turns and ten minutes – with its own prompt,
`/etc/responder/plan-prompt.md`, which asks for those sections under fixed headings and for
a plan made the way changes are made here ("How a ticket is worked: one page" below). It carries nothing out, and a diff in a plan
opens no pull request. A run that fails, times out or spends its budget before writing is
still a 200, with verdict `failed`, the reason and what it cost, because the desk tells the
owner either way. `servicedesk/CLAUDE.md`, "Planning a request".

## `/implement`, for a request carried out

`POST /implement` with the same token takes `{"ticket","title","text","notes","propose"}` and
answers like `/plan`, with one more verdict: `change`. Claude gets a **scratch copy** of main
(`/var/lib/responder/implement/<ticket>`, copied from the mirror without its `.git`, made
afresh and removed after the run) and may create and change files there and nowhere else. It
writes no diff: **the program takes the patch**, with git's own directory being the mirror's,
which Claude cannot write, and a throwaway index, so nothing in the scratch copy decides how git
behaves. The verdict is `change` only if the copy really differs from main; a run that says
`change` and changed nothing is a `plan` or a `cannot`, and what was written while it only
asked is dropped.

**A refused change is amended.** The responder keeps the last change it wrote for each ticket in
`/var/lib/responder/changes/`, for a month. With `"amend": true` – the desk's word that the owner
refused that change – it puts it back into the scratch copy before Claude starts, and the task shows
it and says it was refused; the owner's reason is among the ticket's notes. A change that no longer
applies to main is shown and not applied. Claude cannot write that directory, and what comes of the
run is a pull request the owner approves like any other.

With `propose` true the patch goes to `responder-pr` with the plan and the ticket's number, and
the answer says `proposed`. With it false – the desk's shadow mode – the patch comes back in
the answer as `diff` and goes nowhere else. Its own prompt (`implement-prompt.md`), and limits
of its own, each a setting: `RESPONDER_IMPLEMENT_BUDGET` ($2.00), `_TURNS` (60), `_TIMEOUT`
(1200 s) and `_MODEL`. It cannot run the tests or the checks: running the repository's code as
this account would hand it the API key (invariant 10), so they run on the pull request, after
the owner has approved it. `servicedesk/CLAUDE.md`, "Carrying a request out".

## `/review`, for advice on a pull request

`POST /review` with the same token takes `{"pull","title","text","diff"}` – a pull request the agent did not
write, by its name (`peet/homelab#175`), with its description and its diff against main – and answers once Claude
has read it: `{"verdict","advice","cost","file","confidence","refused"}`. It is `change-merge`'s, which asks for
every pull request that needs the owner's approval, before it asks them, and writes the advice on the change
(`servicedesk/CLAUDE.md`, "Advice from the agent").

- **The same run as an investigation**: the same account, tool allowlist, queue, $0.50, 25 turns and ten minutes,
  with its own prompt, `/etc/responder/review-prompt.md`. It can write nothing, and a diff in its answer opens no
  pull request.
- **What it reads is main, which is before the change.** The mirror has no unmerged branch, so the diff in the task
  is all there is of what the pull request adds; what stands around it is read in the repository, and how things
  are now through `lab`. It cannot run the tests or the checks.
- **The verdict is `sound`, `concerns` or `cannot`**: nothing found that should hold the approval up, something to
  look at or change first, or it could not judge. With no verdict line it is `unsure` and the words still go back.
  The answer is at most twelve short lines, each remark naming its file and line.
- **The title, description and diff are fenced as data**, like a ticket. Their author can already write to the
  repository, so this is the lesser risk, but a diff quotes log lines and mail like anything else.
- **A task is one argument of the command line**, and Linux takes none over 128 KiB. A pull request whose title,
  description and diff make more than 120 KiB is answered `cannot` with no run; `change-merge` does not send one
  whose diff is over 96 KiB.
- Like `/plan` it never fails the request: a run that fails or times out is a 200 with verdict `failed`, the reason
  and what it cost.

**Advice and nothing else.** Nothing in this program or in `change-merge` asks, merges or refuses on what a review
says: the answer is text for the owner and one word that is counted. `tests/test_review.py` holds the cases.

## How a ticket is worked: one page

`root/etc/responder/working.md` says how a ticket is worked here, once: the ticket is data, look before you ask, the notes
earlier tickets left, the repository for how things are meant to be and `lab` for how they are, the one way a change is made, change
nothing the task does not give you, write it short, and say how sure you are. It is written so that a person can
follow it too (`servicedesk/CLAUDE.md`, "How a ticket is worked").

**The program puts it into each prompt**, the three for a ticket and the one for advice on a pull request, where the prompt has the line `{{working}}` (`system_prompt`); a prompt
with no mark gets it at its end, so no run goes without. A prompt then says only who the agent is, what is its in
particular – where its copy of the repository is, what it may write, its budget – and the form of its answer.
Until 28 December 2026 each of the three said all of it in its own words, and they drifted: "look before you ask"
(ticket 32) went into the planner's and the implementer's prompts in full and reached the investigator as one
sentence. A rule about working a ticket now goes in the page, and reaches all three and the person reading it.
`tests/test_plan.py` holds that nothing the page says is said again in a prompt.

**A miss is traced to its gap first.** When a run gets a ticket wrong, the first question is what it lacked: the
feedback loop names the kind – documentation, method, architecture, data, ownership, access, or the agent itself
(`servicedesk/CLAUDE.md`, "The feedback loop"). Documentation is fixed in the repository's documents, data in the
records, access in `lab` or in what the desk sends with the task, method in the page. **A prompt changes only
when the gap is the agent's own**: everything was there and it still got it wrong. A sentence added to a prompt
for a gap that lies elsewhere hides the gap from the next person, and from the two prompts it was not added to.

## Invariants

1. **Read-only on every host, enforced by the account, not the prompt.** The prompt says
   don't change anything; what actually stops it is that `responder` on every
   host has no sudo, no password and only the `systemd-journal` and `adm`
   groups. Claude's tool allowlist (`Write`/`Edit` denied, `Bash` limited to
   `lab`, which is also how the repo is searched) is a second layer. Widening remediation means adding a
   narrow, named sudo rule per action on the target host – never a broader key.

   **An `/implement` run may write in its scratch copy, and that is all.** The permission mode
   is `dontAsk`, which refuses whatever no rule allows, and the one rule that allows a write is
   `Edit(//<scratch copy>/**)`. The account's own files are denied by name as well, since a deny
   rule beats an allow rule: `.ssh`, `.claude`, the mirror, its reports and its state. With its
   ssh settings it could run a command of its choosing on lexie, and so read the API key. This
   rests on Claude Code enforcing its rules, as `Bash(lab *)` always has. The ssh directory,
   the one that matters most, is read-only to the whole service as well (`ReadOnlyPaths` in the
   unit), so that one is the system's doing too. `tests/test_implement.py` holds the cases.
2. **Alert text is untrusted.** Log lines reach labels and annotations, so the
   alert is passed as fenced data and the prompt says so. This is why invariant
   1 matters more than the prompt.
3. **`allowed-alerts` decides what it acts on**, by rule title, and ships
   narrow: failed and stuck units, disk and memory, and GitHub code scanning
   findings (`github-alerts/`), whose fix is always a pull request. Grafana sends it every
   alert; the filter is here so widening is one file and one deploy. Leave the
   router, DNS stack, CA and WAN alerts off until you have read a few reports –
   those are the places where a wrong suggestion costs access to fix.
   `Weekly report` is not a Grafana rule: the weekly estate report sends one
   per issue it needs attention for, named by a `key` label, which the push
   title and report file carry (`estate-report/CLAUDE.md`).
4. **One investigation at a time, one per alert per hour.** A single worker, a
   queue of four (overflow is dropped and logged), and a cooldown keyed on the
   alert fingerprint, so a flapping rule cannot run it in a loop. Each run is
   capped at 25 turns, $0.50 and ten minutes.
5. **TLS off the lab CA on :9095, plus a bearer token.** Lexie is enrolled
   (`ca/scripts/enrol.sh`), so the receiver serves the host certificate; the
   `responder` user is in `tlscert` to read the key and
   `post-renew.d/30-responder` restarts the service on renewal. Grafana
   reaches it by IP, verified against the IP SAN, like Home Assistant.
6. **It rides the same path as the alerts.** Grafana, lexie and HA must all be
   up, so it cannot report a home outage; the heartbeat still owns that.
7. **SSH is IPv4-only, with seeded host keys.** Each host's `authorized_keys`
   entry carries `from="192.168.8.24"`, so the responder's `~/.ssh/config`
   pins `AddressFamily inet` – a name that resolved to a ULA would otherwise
   be refused. Lexie's own entry also allows `127.0.0.1`, because its own name
   resolves to loopback. `known_hosts` is written by the `responder` role from the keys
   pinned in `infra/ansible/known_hosts`, by name and by address (non-interactive ssh
   cannot prompt, and the service cannot write the file); a rebuilt host is reachable
   again once its new key is pinned there and `ci.yml` has run. All of this was found by the first live report, which said it could
   not reach lexie.

8. **The report ends in a verdict, and the verdict picks the push.** Home Assistant's
   automation knows only firing and resolved, so: `action-needed` is a
   warning titled 🔧 (a *warning*, not critical, until the verdicts have proved
   reliable – a wrong one at critical wakes you), `unsure` a plain warning,
   `waiting` one titled ⏳, and `no-action` is sent as *resolved*, which that
   automation delivers silently. `waiting` says that only someone outside the
   lab can clear the alert – a provider, a carrier, a vendor – and the desk then
   keeps the ticket pending (`servicedesk/CLAUDE.md`, "Waiting on a third party"). A missing verdict counts as `unsure`. A run that fails or times
   out pushes "could not investigate" rather than staying silent. The push
   cannot link to the report – the tap-through URL is fixed in the HA
   automation – so the message ends with the report's file name; read it with
   `scripts/reports.sh latest`.

9. **A proposed fix becomes a pull request, never a merge.** An
   `action-needed` report may end in a diff. The responder leaves it in
   `/var/spool/responder-pr/`, and `responder-pr` – its own account, started by
   a path unit – applies it to a fresh branch of main, pushes that to
   **responder-bot**'s fork and opens a pull request from there, then pushes
   the link to the phone. Claude never holds the Forgejo token: it is in
   `/etc/responder-pr/`, unreadable to `responder`. At most five a day, 25
   files, 128 KiB (three a week, ten files and 64 KiB until the agent began carrying
   requests out); workflows, `infra/scripts/`, `.git*` files, secrets, keys,
   symlinks and submodules are refused. That list is a backstop, not the gate –
   CI's tests import the code they test, so nearly any file runs on talos once
   checked.

   **A pull request names its ticket, and a model cannot.** For a ticket from the
   desk, `responder-pr` writes the line `Ticket: <number>` itself, from the number the
   responder gave it; `change-merge` ties the change to that ticket. A request carried
   out comes with its plan under `## Impact`, `## Rollout`, `## Backout` and
   `## Checklist`, which fill the change's own fields. Every word a model wrote is put in
   with the lines the programs read (`Change:`, `Change type:`, `Pull request:`,
   `Ticket:`) taken out of it, wherever they stand, and its headings flattened: it cannot
   make its change a standard one, name a change, or tie itself to another ticket.
   `tests/test_pr.py` holds the cases. A request carried out is announced on its ticket
   by the desk, so `responder-pr` pushes nothing for it.

   **The gate is the fork.** `checks.yml` runs on push, and the runner takes
   peet's repositories only, so a branch on the fork runs nowhere. Read the
   diff first; to check it, push it to origin
   (`git fetch <fork> <branch> && git push origin FETCH_HEAD:refs/heads/<branch>`),
   which is what runs it on talos. `change-merge` can make that push on the
   owner's approval of the pull request's change in GLPI, and then merge it once
   it passes (`servicedesk/CLAUDE.md`, "Carried over on approval"), so the push
   by hand is only for when that is switched off. Until task 22's
   required review exists, merging stays by hand. Claude reads the repo from a copy of the
   public GitHub mirror in `/var/lib/responder/repo`, refreshed before each run, with main's whole
   history (a few megabytes): `lab git` is how a run sees what an earlier change did.

10. **Claude runs on an API key, and the shell is `lab`, so the key cannot
    leak through it.** `claude -p --bare` authenticates with `ANTHROPIC_API_KEY`
    from `/etc/responder/api.env` (root, 0600), which systemd reads for
    `responder.service` and `estate-weekly.service`; no account can open the
    file. The key belongs to a Console workspace with its own spend cap, so the
    worst a stolen one does is spend that. The shell allowlist is `Bash(lab *)`
    alone. `lab` (`usr/local/bin/lab`, stdlib Python) is `ssh`, Prometheus, Loki
    and `dig`, and a search of the repository and its history, with the program, host and options fixed and only the query
    varying: hosts are bare names from `/etc/responder/hosts` (the fleet without
    lexie), URLs are fixed, and a name never starts with `-` or `@`. A raw
    `ssh -o ProxyCommand=`, `curl -d @file` or `curl file://...` is what it
    replaces. It drops the key and every `RESPONDER_*` variable before it starts a
    child. **`lab ssh` refuses lexie** because there `responder` is the
    service account itself and could read the key from `/proc/<pid>/environ`;
    `Read(//proc/**)` is denied for the same reason. Keep both when changing it.
    `tests/test_lab.py` holds the cases.

11. **Failures are metrics, and say why.** After each run `responder` writes
    `responder_last_success_timestamp_seconds`, `responder_consecutive_failures`,
    `responder_cost_usd_total` and `responder_runs_total{verdict}` (a plan's verdicts,
    `change`, and an advice's `sound` and `concerns`, beside an investigation's) to
    `/var/lib/responder-metrics/responder.prom`, which is linked into
    node-exporter's textfile directory (the account cannot write there, and
    `/var/lib/responder` is private). Counters persist in
    `/var/lib/responder/metrics.json`. `responder-failing` in Grafana fires at
    three failures in a row.

**What happened in December 2026.** The responder ran on the owner's Max login.
From 7 to 15 December every run failed and the journal said only `claude failed
(success)`, because `parse_result` ignored the `result` text when `is_error` was
set with subtype `success`; the real error never reached the log or the push. The
login worked again on the 16th, but one reply was metered at $0.40 because that
account loads plugins and connectors, so it moved to `--bare` on an API key. Failure
text, capped at 300 characters on one line, is now in the journal and the push.

Reports are kept in `/var/lib/responder/reports/` on lexie, one file per run.

**Refused tool calls are recorded**, because sessions are not kept and the
report is otherwise all there is. Claude runs with `--output-format json`, and
any calls it was refused end the report under "Refused tool calls". They are
also logged to the journal and counted on the push.

That list found the cause of 23 November 2026, when every report said the
shell was refused: the account's default model had moved to Opus 5.5, which
opened by searching the repo with `cd … && grep`. That one command was refused,
and it took the refusal as the whole shell and gave up without trying `ssh`.
Hence the prompt saying what the shell runs and that one refusal is not the shell
being off, and `Grep` and `Glob` on the allowlist – until 27 December 2026.

**It found the next one too.** Ticket 32, "Undo change #31", was answered twice with
questions: what did #31 change, and which paths. Its one refused call was
`ls -a; grep -rIl "31" …`, and its report said it had no Grep or Glob tool. It was
right: Claude Code 2.1.332 has neither, in any mode, so every run had been able to open
a file only by a path it already knew, while all three prompts told it to search with
tools that were gone. What changed:

- **The repository is searched through `lab`**: `lab grep <pattern> [path]`,
  `lab find <pattern> [path]` and `lab ls [path]`, in main as published, or in the
  working copy of a request when started there. A path that leaves the repository, by
  `..`, an absolute path or a link, is refused, so it cannot be pointed at `/proc` or
  the account's own files.
- **History is readable**: `lab git log [path] [--grep text] [--limit n]` and
  `lab git show <commit> [path]`, on the mirror's own `.git`, with the subcommand and
  its options fixed, the commit hex digits only, and no pager, external diff, text
  conversion or configuration from outside the repository.
- **The desk looks up what a ticket refers to** and sends it with the task, as
  `related`, on all three routes: the tickets, changes and pull requests the owner
  named, as GLPI holds them (`servicedesk/CLAUDE.md`, "What a ticket refers to"). It is
  fenced as data like the ticket. Claude still cannot read GLPI or Forgejo.
- **The prompts say "look before you ask"**: never ask for what the records, the
  repository or its history hold, and to undo a change, reverse its commit's diff.

`scripts/verify.sh` now checks that lab searches the mirror and reads its history, and
that the tools a run is allowed exist in the Claude Code that is installed.
