# infra

The programme that makes this estate run itself while staying something a
person can take over at any moment. OpenTofu owns the guests, Ansible owns what
is on them, and Git is how desired state changes. This file records the intent
and the decisions behind it, so a later change can be checked against them.

## Intent

Routine operations run without a person, and at any time someone can take over
using only this repo, OpenTofu, Ansible and Git.

Success means all four of these:

- routine operations run hands-off for a sustained period
- a person completes a real change and a real incident from the repo and docs alone
- every automated action traces to a trigger, a runbook, a commit and an outcome
- a weekly email lists incidents resolved and actions taken

## Decisions

| Area | Decision |
|---|---|
| Scope | The whole estate; Sogode's services are part of it |
| Operating model | Shared: people and the agent work on the same repo and pipelines |
| Known alerts | Exact-match rules run approved runbooks, with no LLM involved, so they work with the WAN down |
| Anything else | Claude Code investigates and advises, and may run allowlisted runbooks |
| Every alert is a ticket | In GLPI, worked in three lines: exact rules then a small model, a stronger model, then the owner. Any ticket may reach the models, so the helpdesk address takes mail from the lab and the VPN only. The phone gets criticals at once and warnings only at third line (decided 16 December 2026) |
| What runbooks may do | Cause outages or destroy data if written to, so destructive ones snapshot first |
| Desired state | Changes only through Git and CI; runbooks do operational acts live and log each one |
| Runbooks go live together | On 16 December 2026 the owner decided every listed runbook acts from day one, overriding shadow-first and one at a time. Safeguards instead: exact allowlists, a forced command and exact sudoers on each host, at most three runs per runbook, host and unit in 24 hours, the action log first, and `mode = "shadow"` to switch one off – `runbooks/CLAUDE.md` |
| Merging | The agent merges its own changes when checks pass |
| Every pull request has a change | `change-merge` on lexie opens one in GLPI for any pull request that names none. A change that is not material is a standard change, marked `Change type: standard` in the pull request: no approval, merged by whoever opened it once its checks pass. Any other waits for the owner's approval there (decided 24 December 2026) – `servicedesk/CLAUDE.md`, "Every pull request has a change" |
| A change's plans are in GLPI's own fields | Impacts, Deployment plan, Backup plan and Checklist, with the reason left in the description, whoever opens the change. Only GLPI's classic API can write them, so it is on again, for lexie alone and for that one write (decided 24 December 2026) – `servicedesk/CLAUDE.md`, "The plans of a change"; `glpi/CLAUDE.md`, invariant 3 |
| A request can be planned by an agent | A ticket assigned to `homelab-agent` in GLPI gets an implementation plan, written read-only by the responder at $0.50 a run and filed as a change linked to the ticket. It asks on the ticket when it cannot plan, and carries nothing out (decided 25 December 2026) – `servicedesk/CLAUDE.md`, "Planning a request" |
| A request is carried out by the agent | Where the desk is set to it, a ticket line 1 reads as a request goes to the agent, which writes the change in a scratch copy of the repository; the responder takes the patch and a pull request follows from responder-bot's fork, naming the ticket. Nothing is merged or applied without the owner's approval. It ships in shadow, where the change is only shown on the ticket (decided 25 December 2026) – `servicedesk/CLAUDE.md`, "Carrying a request out" |
| The agent looks before it asks | The agent cannot read GLPI or Forgejo, so the desk sends it what GLPI holds for the tickets, changes and pull requests the owner names on a ticket, a number as a ticket and as a change; only the owner's own words are followed. It searches the repository and reads main's history through `lab`, since Claude Code no longer has a search tool (27 December 2026, after ticket 32 was answered with questions the records could answer) – `servicedesk/CLAUDE.md`, "What a ticket refers to" |
| A missed backup does not wake anyone | A guest's backup to sally, OVH's of ruby and jennie, and the off-site copy each alert as a warning when a night is missed, and become a Medium ticket. A pool at risk on sally is still critical (decided 25 December 2026) – `grafana/CLAUDE.md`, "Alerting" |
| A merged change is closed on evidence | `change-merge` follows a merge in the action log: applied by the runner with nothing left, the change is closed; left for a person, it is in review until the log shows their playbook run from a checkout that has the merge; failed or never seen, it stays in review and alerts. A pull request names the tickets it settles (`Ticket: 17`), and a ticket someone raised is solved once its changes are closed (decided 25 December 2026) – `servicedesk/CLAUDE.md`, "Closing on evidence" |
| A change that waits for the owner | Is approved in GLPI: the change lists the pull request, the pull request names the change, and the owner's approval merges it, through `change-merge` on lexie (decided 24 December 2026) – `servicedesk/CLAUDE.md`, "Merging on approval" |
| A pull request written by AI is approved, then checked | One from responder-bot's fork has never been run by CI. The owner approves its diff on its change in GLPI; only then does `change-merge` push that commit to origin, where talos checks it, and merge it once it passes (decided 25 December 2026) – `servicedesk/CLAUDE.md`, "Carried over on approval" |
| A pull request written by AI is checked before the owner is asked | Its commit runs the checks on talos in a sandbox with no network and no credentials, started by `change-merge` from a workflow that is main's own. The owner is asked once the checks have passed, and a failure goes back to the agent without anyone being asked; it was live from the start, with no shadow period. The checks with talos's reach still wait for the approval (decided 27 December 2026) – `servicedesk/CLAUDE.md`, "Checked before you are asked", and `talos/CLAUDE.md` invariant 5 |
| Standard changes come from a catalogue | `servicedesk/standard-changes.toml`, read from main by `change-merge`. It lists what is never a standard change, whoever says so, and the kinds of change the agent may carry through with nobody asked: worked out from the diff, for a ticket the owner raised, once its checks have passed in the sandbox. Changing the catalogue is never a standard change. One kind to begin with, a dashboard, and no shadow period (decided 27 December 2026) – `servicedesk/CLAUDE.md`, "Standard changes, by the catalogue" |
| A refusal is the agent's to answer | The owner refuses the approval of a change the agent wrote and says why: `change-merge` closes the pull request and ends the change, and the desk gives the ticket back to the agent with those words. The agent amends the change it wrote, which becomes a new pull request and a new change. Three runs for a ticket; no reason, no run (decided 25 December 2026). A refusal that takes the request back ends it instead: line 1's model sorts the owner's words, the ticket is solved as withdrawn, nothing more is run and no line is scored for it (27 December 2026, after ticket 44) – `servicedesk/CLAUDE.md`, "Refused with a reason" |
| An alert that keeps coming back is a problem | Three tickets solved for one alert on one target in thirty days: the service desk opens a problem in GLPI, ties the tickets to it and opens a ticket asking the agent for a lasting fix; the problem is solved once that ticket is and thirty days pass without the alert being solved again. In shadow, where it starts, it only writes to its journal what it would open (decided 25 December 2026). A gap is a problem too: three tickets on one application whose lines fell short for want of the same kind of thing, as the feedback loop scored them, open one that lists them and asks nothing of the agent, since what to do about a gap is the owner's to decide (decided 27 December 2026) – `servicedesk/CLAUDE.md`, "Problems" |
| A ticket can wait on a third party | Line 2 may find that only someone outside the lab can clear an alert. The ticket is then the owner's and pending in GLPI, with one push, and its resolve solves it; "still firing" is said once a day on a ticket the owner has, not at every repeat (decided 25 December 2026) – `servicedesk/CLAUDE.md`, "Waiting on a third party" |
| A container is rebooted on the owner's approval | `reboot-guest` is an engine rule that waits for an approval, as `restart-core-unit` does: line 2 proposes it, the change asks the owner, and the engine reboots the guest once and proves it came back, with its alerts paused meanwhile. The eleven containers the runner reaches; never lexie, the VMs, the CA, the hypervisor or the hosts outside (decided 25 December 2026) – `runbooks/CLAUDE.md`, "Rules that wait for an approval" |
| A runbook that acts is a standard change | The owner approved the engine's list beforehand, so the service desk records each run that acted as a change in GLPI once it has run: tied to its ticket, closed if it worked, in review with the owner if it failed (decided 25 December 2026) – `servicedesk/CLAUDE.md`, "Runbooks under changes" |
| A runbook that should not run unasked waits for an approval | A rule in `approval` mode is matched by no alert. It runs only under a change in GLPI that begins with exactly that run and that the owner approved within a day, once; the engine reads that in GLPI itself and takes nobody's word for it (decided 25 December 2026). First rule: `restart-core-unit` – `runbooks/CLAUDE.md`, "Rules that wait for an approval" |
| Data sent to a model | One supplier, under its commercial terms. What each caller sends, what does not leave and the choices made on purpose are written down as the lab's data contract, and a new caller adds its row in the same change (decided 27 December 2026) – "Data and the model" below |
| The desk's measures are agreed beforehand | Seven measures, cost among them, are named in the `servicedesk` role with a target each. A target still to be found is written down as such and published as none. What the models cost is kept by ticket, and every measure says whether a person or an alert raised the ticket (decided 27 December 2026) – `servicedesk/CLAUDE.md`, "What it is held to" |
| What a line recommended is compared with how the ticket ended | Once a ticket has stayed solved, the service desk scores what each line said on it: from the records where they say, and against the owner's own words where they do not. Nothing to compare with is a result too. It is the measure the lines are held to, and it changes nothing but the desk's own records (decided 27 December 2026) – `servicedesk/CLAUDE.md`, "The feedback loop" |
| How a ticket is worked is written once | One page, `responder/root/etc/responder/working.md`, which the program puts into the instructions of line 2, the planning agent and the agent that carries requests out, and which a person follows too. A prompt says only who the agent is, what is its in particular and the form of its answer. A miss is traced to what the line lacked first, and a prompt changes only when the gap was the agent's own (decided 27 December 2026) – `responder/CLAUDE.md`, "How a ticket is worked: one page" |
| The agent keeps what it learns | What the owner's words showed a line lacked on a ticket becomes a dated note on the page of that ticket's application, in `peet/homelab-agent`: a private repository on Forgejo, mirrored nowhere. The service desk writes the notes, the owner edits the pages as they like, and the page goes with each later task on that application, as data. The responder holds no key to it. Live from the start, with no shadow period, by the owner's standing choice (decided 27 December 2026) – `servicedesk/CLAUDE.md`, "The agent's own view" |
| The agent advises where changes are approved | A pull request the agent did not write is read by it, read-only, before the owner is asked, and what it says goes on the change as "Advice from the agent – not an approval". The request for approval is held for it, half an hour at the longest (since 29 December 2026), so it is the last thing on the change. Nothing is asked, merged or refused on what it says, and it is compared afterwards with how the diff ended. Live from the start, with no shadow period, by the owner's standing choice (decided 27 December 2026) – `servicedesk/CLAUDE.md`, "Advice from the agent" |
| Git home | Forgejo primary, mirrored to GitHub, with a separate deploy runner acting only on `main` |
| Restarts | Staggered service restarts by runbook, DNS hosts one at a time |
| Reboots | lenora, ruby and jennie may reboot unattended only for security updates, after a successful backup, before 06:00, with the reason recorded and service restoration verified afterwards (decided 10 November 2026) |
| Order | Full migration to OpenTofu and Ansible first, then autonomy |
| Backups | Proxmox Backup Server on sally, a dedicated Dell, out of the agent's reach; ruby and jennie rely on OVH's daily snapshots, and ruby also has an off-site copy of its own (16 December 2026), because its mail and databases existed nowhere else |
| Secrets | Bitwarden Secrets Manager is the source of truth; `~/projects/homelab-private` is a cache of it. No encrypted copy in Git, and no separate break-glass export for now, by choice |
| Weekly email | A new section of `estate-report`, sent only to the owner |

**Never without a person:** exposing secrets or services, and outward-facing
actions. The limits are enforced by what each account can do, not by what a
prompt says, because alert text carries untrusted log lines.

The agent merging its own work needs a condition, because `main` is mirrored to
a public repository: a merged secret is published. The required checks must
include secret scanning, and any change that exposes a service or touches an
outward-facing path must wait for a person.

The router and Home Assistant OS cannot be fully managed by Ansible, so they
stay documented or specially handled.

ruby and jennie run themselves day to day, security updates and the reboots above
included. A material change to them – configuration, a new service, firewall or
mail settings – lands by pull request with the owner's approval. So does a
material change anywhere else in the estate.

## Changing main

`main` is protected, administrators included: changes land by pull request, and only
once `checks / checks (push)`, which includes the secret scan, has passed on a branch
that is up to date with `main`. No approval is required, so automation can merge its
own work. A change that exposes a service or touches an outward-facing path still
waits for a person, even when the checks pass.

That person need not open Forgejo. A change in GLPI that lists the pull request, on a pull
request that names the change, is merged by `change-merge` on lexie as soon as the owner
approves the change there and the checks have passed – `servicedesk/CLAUDE.md`, "Merging on
approval". The owner's approval in GLPI is the person; the protection of `main` is unchanged.
A pull request from the responder's fork, which no check has run on, is pushed to origin by
`change-merge` on that same approval and merged once its checks pass ("Carried over on approval"
there).

Every pull request has a change in GLPI: `change-merge` opens one within a minute and writes its
address into the pull request's description. A change that need not wait for a person is a standard
change, and says so with a line of its own in that description, `Change type: standard`; nobody is
asked. That line holds only for a diff that touches nothing in the `never` list of the catalogue,
`servicedesk/standard-changes.toml` on main; one that does is a normal change whatever it says. The
agent's pull requests cannot say it at all: `change-merge` works out from the diff whether one is of a
kind the catalogue lets the agent carry ("Standard changes, by the catalogue" there).
Without that line the owner is asked for approval on the change, and the approval merges it.
Either kind is closed by `change-merge` once the action log shows the merge applied, and waits in
review while a person still has a playbook to run for it – `servicedesk/CLAUDE.md`, "Closing on
evidence". A line `Ticket: <number>` in the description ties the change to the ticket it settles, and
the headings `## Impact`, `## Rollout`, `## Backout` and `## Checklist` there fill the change's plans.

## Landing a change

Every change, to a guest or anything else, follows these steps. Push to Forgejo
(`origin`), never to GitHub.

```sh
cd ~/projects/homelab
git status                      # must be clean, on main
git switch main
git pull origin main
git switch -c short-branch-name
```

Make the change, then check it locally and commit:

```sh
infra/scripts/ci-checks.sh      # the same checks CI runs
git add -A
git status                      # read what is staged; no secrets, no stray files
git commit -m "area: what changed and why"
git push -u origin short-branch-name
```

Then, in the Forgejo web UI at `https://git.sogode.com/peet/homelab`:

1. Open **Pull requests**, then **New pull request**, with `main` as the base and your
   branch as the compare. Forgejo also offers a link right after the push.
2. Give it a title and a short description: what changed and what the runner will do
   on merge. Unless the change exposes a service or touches an outward-facing path, add
   the line `Change type: standard`. If it settles a ticket, add `Ticket: <number>` on a
   line of its own.
3. Wait for `checks / checks (push)` to pass. If the branch is behind `main`, use
   **Update branch** and wait for the checks again.
4. Merge with **Rebase and merge**, and tick **Delete branch after merge**. If the
   change exposes a service or touches an outward-facing path, wait for the owner, who
   is asked for approval on its change in GLPI.

Or do the same from the terminal, through Forgejo's API. Create an access token in
Forgejo (Settings, Applications) with the `write:repository` scope, and put it in
`FORGEJO_TOKEN` without typing it into shell history – from a password prompt, for
example. The helper sends it in a curl config on stdin, so it never appears in a
process list. Run from the repo root, where the CA certificate path resolves:

```sh
read -rs FORGEJO_TOKEN && export FORGEJO_TOKEN     # paste the token, press Enter
API=https://git.sogode.com/api/v1/repos/peet/homelab
fj() {
  curl -sS --fail-with-body --cacert ca/rootca/certs/root.crt -K - "$@" <<EOF
header = "Authorization: token $FORGEJO_TOKEN"
EOF
}

# open the PR from the branch you pushed
BRANCH=$(git branch --show-current)
PR=$(fj -X POST "$API/pulls" -H 'Content-Type: application/json' \
  -d "$(jq -n --arg h "$BRANCH" --arg t "$(git log -1 --format=%s)" \
        '{head:$h, base:"main", title:$t, body:"What changed, and what the runner does on merge."}')" \
  | jq -r .number)
echo "PR #$PR"

# wait for the checks: prints pending, then success or failure
until [ "$(fj "$API/commits/$(git rev-parse HEAD)/status" | jq -r .state)" != pending ]; do sleep 10; done
fj "$API/commits/$(git rev-parse HEAD)/status" | jq -r .state

# only if the branch is behind main: rebase it, push nothing, then wait for the checks again
fj -X POST "$API/pulls/$PR/update?style=rebase"

# merge, and delete the branch afterwards (skip this for a change that waits for the owner)
fj -X POST "$API/pulls/$PR/merge" -H 'Content-Type: application/json' \
  -d '{"Do":"rebase","delete_branch_after_merge":true}'
```

The merge is refused until the checks have passed and the branch is up to date with
`main`, so a failed or stale run stops it rather than landing.

Back in the terminal:

```sh
git switch main
git pull origin main
git branch -d short-branch-name
```

Then confirm the runner applied it: `Actions` in Forgejo shows the apply run, and the
host itself shows the result. `infra/scripts/apply.sh --plan <old> <new>` says what a
merge would run. A change to a host out of the runner's reach is printed in the run
for a person, who runs the named playbook from the checkout, after `git pull`.

## Apply on merge

After the checks and the GitHub publish, `infra/scripts/apply.sh` runs the playbooks
whose sources a merge to `main` changed. It runs with a deploy key on `talos`, set up
by `ansible-playbook deploy-access.yml`. See what a merge would do without applying it:
`infra/scripts/apply.sh --plan <old> <new>`.

It can only reach the services whose roles are safe to run unattended. `pistis`,
`lenora`, `talos`, `lexie`, `ruby` and `jennie` are out of its reach, and a change to
any of them is printed for a person, with the playbook and the hosts to run it for. The
same list goes into the action log as the merge's own entry, `apply:merge`, and each
person-run playbook records its run there too: that is what closes the merge's change in
GLPI (`servicedesk/CLAUDE.md`, "Closing on evidence"). A new directory or role the runner
does not reach needs a row in `apply.sh`'s `person_rows`, or its changes wait for a
person to close them.

A change to `FLEET` runs `enrol.yml`, which re-issues any reachable host whose
certificate names differ, through talos's restricted key on pistis. pistis allows
only the names a person approved there with `ca.yml` – `ca/CLAUDE.md`.

`infra/scripts/tofu-apply.sh` does the same for OpenTofu, when a merge changes
`infra/tofu`. A guest changed by hand is reported as drift, not overwritten. It refuses
any plan that deletes or replaces something, so a person applies those. Its Proxmox
token is `tofu-apply@pve!apply`, with the `TofuApply` role: guest configuration and
power, but no console, guest agent or rights over users.

## Action log

Every automated action writes to the audit trail before it acts and again when it
finishes, using `infra/scripts/action-log`: who, the trigger, the action, the commit,
the targets, the outcome and a link to the run. Query it in Grafana with
`{identifier="homelab-action"}`. A `started` line with no matching `finished` line is
an action that died halfway. If the entry cannot be written, the action does not run.

The `homelab-actions` dashboard shows it, Loki keeps it for a year, and
`infra/scripts/verify-action-log.sh`, run on `talos`, proves the path end to end.

## Data and the model

The lab sends data to one supplier of language models, Anthropic, over its API. This is the
lab's data contract: where the six questions about data that leaves stand, what each caller
sends, and the choices made on purpose. The supplier's terms are as read on 27 December 2026.
A line marked **TBC** is for the owner to settle, and stays marked until it is.

| Question | Where it stands |
|---|---|
| Who owns the data and what is derived from it | The customer keeps its rights to what it sends and owns what comes back, and the supplier may not train models on either (Commercial Terms, section B). What the lab learns stays in the lab's own records: GLPI, this repository and the reports on lexie. |
| Where it lives and how it is used | In the lab: GLPI, Loki, Prometheus and this repository. At the supplier: what is sent and what comes back is deleted within 30 days by default, and what its usage policy flags is kept for up to two years. The pages read name no region where it is processed, so the terms do not fix one. For this lab it does not matter where that is: the owner's choice, 27 December 2026. |
| The parties, and who is not one | The owner, as the customer of the Console workspaces whose keys the lab uses. Anthropic, PBC, which is who the owner's account is with (the terms name Anthropic Ireland, Limited for a customer in the EEA, Switzerland or the UK, and Anthropic, PBC otherwise). Its sub-processors, listed at `anthropic.com/subprocessors`. Not a party: whoever mails the helpdesk, and whoever a log line names. |
| The terms it rests on | Anthropic's Commercial Terms of Service (effective 17 June 2025) and its Data Processing Addendum (effective 24 February 2025), which makes the customer the controller and Anthropic the processor. They came with the Console account; the lab has negotiated none of its own. |
| Which takes precedence | The addendum over the Commercial Terms where they conflict, and the standard contractual clauses over both. Nothing of the lab's overrides them: this section records what the lab does within them. |
| What happens at the end | Either side may end it. Within 30 days the supplier returns customer data on request and deletes its copies, apart from what the law makes it keep. Nothing the lab needs is held only there, so closing a workspace loses no record. |

### What each caller sends

| Caller | Model | What goes to the supplier |
|---|---|---|
| The service desk's line 1 (`servicedesk/`) | `claude-haiku-5-5`, the Messages API directly, no tools | The alert or the ticket's text, the runbooks allowed on that host, up to five past solutions of the same title and the last 30 journal lines from Loki |
| The responder: line 2, the planning agent and the implementing agent (`responder/`) | `claude-sonnet-5-5` through `claude -p --bare` | The ticket's text and line 1's notes, what the owner wrote on it, what GLPI holds for the numbers the owner names, the agent's own notes on the ticket's application (the pages of `peet/homelab-agent`: what earlier tickets taught, and what the owner wrote there), and whatever the run reads through `lab`: command output from fleet hosts, Prometheus and Loki queries, DNS answers, and this repository with its history |
| The responder's advice on a pull request (`responder/`, asked by `change-merge`) | `claude-sonnet-5-5` through `claude -p --bare` | The title, description and diff of a pull request that waits for the owner's approval, before it is merged and so before it is published, and whatever the run reads through `lab` as above |
| The service desk's feedback loop (`servicedesk/`) | `claude-haiku-5-5`, the Messages API directly, no tools | The ticket's title and text, what line 2 or the agent recommended, and what the owner wrote about how it ended |
| The weekly report (`estate-report/`) | `claude-haiku-5-5` through `claude -p --bare` | A summary of the week's figures and the issues the checks flagged |
| Claude Code, in a session with the owner | The owner's Max plan | Whatever the session reads: this repository, hosts, GLPI. Max is a consumer plan, so the account's own setting decides: kept 30 days with training off, five years with it on. That setting is off and always was (the owner, 28 December 2026), so these sessions are not trained on and are kept 30 days. The lab's own callers above use API keys under the commercial terms instead: nothing is trained on and it is kept 30 days. |

Each of the lab's own callers has a key of a Console workspace with a spend cap, so a stolen key
spends that and no more.

### What does not leave

- **Secrets.** This repository holds none, and the checks scan its whole history. The responder's key and
  every `RESPONDER_*` variable are dropped before `lab` starts a child, and `lab ssh` refuses lexie,
  where the key is.
- **What the `responder` account cannot read.** On a fleet host a run is that unprivileged account,
  so it sends what that account may read there and nothing else. That is a limit, not a filter:
  nothing removes a name or an address from what it does read.

### Choices made on purpose

1. **Mail from outside senders reaches the model.** A ticket from the helpdesk mailbox is read by
   line 1 like any other, fenced as data, so the sender's address and words go to the supplier. The
   same holds for a log line that names a correspondent, such as ruby's mail log in Loki, when a run
   queries it. Accepted while the helpdesk has few outside senders (27 December 2026); it is to be
   looked at again before customers are pointed at it.
2. **The supplier's API directly, and not a model rented inside a cloud the lab already uses.** What ties
   the lab to this supplier is the two programs that call it: the Messages API
   in `service-desk` and the `claude` command line in the responder and the weekly report. The
   prompts, the records and everything learned are plain text in the lab's own systems, so another
   supplier means changing those callers and nothing else (27 December 2026).

A new caller, a new supplier or a new kind of data gets its row here in the change that adds it.

## Kept out of the automation

These change the router, the ONT or Home Assistant OS, so a person runs them, from
the repo. Each is safe to re-run, and each has a `verify.sh` beside it.

| Script | What it installs |
|---|---|
| `wan-watchdog/scripts/deploy.sh` | The dead-WAN watchdog, on the router |
| `wifi-watchdog/scripts/deploy.sh` | The stale Wi-Fi station watchdog, on the router |
| `router-metrics/scripts/deploy.sh` | The read-only metrics dump and forced-command keys, on the router and ONT |
| `appletv-uk/scripts/deploy.sh` | The Apple TV toggle, on the router and in Home Assistant |

`lenora`'s halves of these (the collector and timers) are in `platform.yml`. The
nightly backup job itself is created by `sally/scripts/backups.sh`, since it holds the
PBS token.

## Tasks

Each task ends with a checkpoint before the next begins.

The order from here is 15's review, 16, 17, 20 and 21; task 22 was added
after the table was numbered.

**Where it stands, 12 November 2026** – pick up here:

- **GLPI**, outside the task list: three PRs – the guest (CT 304, OpenTofu),
  the service, and its public side on ruby. `glpi/CLAUDE.md`, "Building it",
  has the order and the person-run steps between them.
- **GLPI agent**, outside the task list: on every `FLEET` host by `fleet.yml`
  (7 December 2026). pistis, lenora, talos and lexie need a person's
  `fleet.yml --limit`, ruby and jennie `outside.yml`, and sally `sally.yml`
  – `glpi-agent/CLAUDE.md`.
- **Planning agent**, outside the task list: a ticket assigned to `homelab-agent`
  gets a plan as a GLPI change (25 December 2026). The `glpi` role makes the
  account on merge; the desk and the responder need a person's `ci.yml --limit lexie`
  – `servicedesk/CLAUDE.md`, "Planning a request".
- **The agent carries requests out**, outside the task list: live since 26 December 2026,
  after a shadow run that wrote a file. A request becomes a pull request from
  responder-bot's fork, and the owner's approval of its change has it checked on talos and
  merged. `servicedesk_implement_mode: shadow` and a person's `ci.yml --limit lexie` take
  it back – `servicedesk/CLAUDE.md`, "Carrying a request out".
- **Problems on recurrence**, outside the task list: in shadow since its merge
  (26 December 2026), and on a gap the lines keep falling into since 28 December 2026,
  under the same switch. Going live is one line, `servicedesk_problems_mode: live`, and a
  person's `ci.yml --limit lexie`, after the calls have been tried against the real GLPI –
  `servicedesk/CLAUDE.md`, "Problems".
- **A runbook can be asked for by a ticket** (29 December 2026): line 2 may propose any rule the
  engine runs, the desk asks the owner under a change and has it run on their approval. A ticket
  from the weekly report gets the runbook line 2 names, as an alert's does, and line 2 is given
  what the owner wrote on a ticket. All three came from reading the first judged scores, on
  ticket 51 – `servicedesk/CLAUDE.md`, "Asking for a runbook yourself".
- **The agent's own view**, outside the task list (29 December 2026): the notes of
  `peet/homelab-agent`, written by the service desk from what the feedback loop finds a line
  lacked, edited by the owner, and sent with each task on that application. It needs
  `ci.yml --limit lexie`, and then the deploy key that run prints added to the repository once,
  with write access. Not yet seen live. `servicedesk_view_repo` empty and that playbook take
  it back – `servicedesk/CLAUDE.md`, "The agent's own view".
- **The agent's advice on pull requests**, outside the task list: live from its merge, with
  no shadow period. A normal change gets the agent's reading of its diff as a followup, and
  nothing is asked, merged or refused on it. First seen on #178, on 28 December 2026, where
  the owner was asked a minute before the advice came; since 29 December 2026 the owner is
  asked after it, and in a later second, since GLPI showed #181's request above advice written
  in the same one. Not yet seen: `concerns`. `servicedesk_change_merge_advice` empty and
  that playbook take it back – `servicedesk/CLAUDE.md`, "Advice from the agent".
- **shortproxy**, outside the task list: a stack on moby that takes Shorts out
  of YouTube (1 January 2027). Two PRs with a person's signing between them –
  the stack, left stopped; `ca/scripts/make-proxy-ca.sh shortproxy`; then the
  certificate and its probes – `moby/CLAUDE.md`, "shortproxy".
- **daedalus**, outside the task list: a disposable Windows 11 VM for building
  MSIs with WiX, reinstalled from scratch by one `-replace` (12 December 2026).
  Two PRs – its install media on lenora, then the guest – `daedalus/CLAUDE.md`,
  "Building it".

- **Roundcube**, outside the task list: webmail on ruby moved to a Docker stack
  with a repository of its own (14 December 2026), updating itself weekly –
  `roundcube/CLAUDE.md`. **PostfixAdmin** follows it, from 3.3 to 4.0, on ruby's
  own MariaDB. A second PR turns its weekly update on and removes the old install
  and php-fpm – `postfixadmin/CLAUDE.md`.
- **The booking calendar**, outside the task list: cal.diy on ruby at
  `cal.sogode.com`, on the owner's Office 365 calendar (15 December 2026),
  live the same day and probed from jennie. `cal/CLAUDE.md`, "Building it", has the
  person-run steps.
- **The visitor count**, outside the task list: daily totals from ruby's access logs,
  kept for good (16 December 2026). On lexie, so a person runs `ci.yml --limit
  lexie` – `web-visits/CLAUDE.md`.
- **ruby's off-site copy**, outside the task list: restic to a Hetzner project of its
  own, and an alert on the age of OVH's backups of ruby and jennie (December 2026) –
  `offsite/CLAUDE.md`, "ruby has its own", has the person-run steps.

- **13 November:** read the first live night, `{identifier="homelab-action"} |=
  "reboot:security"`: ruby and jennie should each reach `succeeded` after their
  reboot; a `failed` names what did not come back.
- **16 December:** runbooks went live (task 16); read the first days of `{identifier="homelab-action"} |= "runbook:"` for `failed` and `refused`.
- **Around 18 November:** retire the old ruby report (a `propose` PR, then the owner
  runs `outside.yml` for ruby).
- **Around 9 February 2027:** check the off-site test version
  `lock-test/2026-11-10.txt` has gone, now its lock has run out (`offsite/CLAUDE.md`,
  "The bucket"). On 12 November it was still readable and its deletion refused.

| # | Task | State |
|---|---|---|
| 1 | Repo layout, pinned tools, read-only Ansible reach | Done |
| 2 | Secrets handling a person can take over | Done |
| 3 | Forgejo primary, deploy runner, CI that lints and plans only | Done |
| 4 | PBS on sally, guest backups, a tested restore | Done 11 Nov 2026: sally wakes at night, backs up, mails the result and powers off – `sally/CLAUDE.md` |
| 5 | Import all guests into OpenTofu, with a no-change plan | Done |
| 6 | Fleet roles: hygiene, apt, node-exporter, Alloy | Done |
| 7 | CA and enrolment | Done |
| 8 | Prometheus, Loki, Grafana | Done |
| 9 | DNS stack | Done |
| 10 | Application services: Forgejo, moby, media | Done |
| 11 | lenora, metis, hermes, watchdogs (hermes's role first runs when a lab next has it on) | Done |
| 12 | ruby and jennie, run by a person; router documented; lexie and talos | Done |
| 13 | Apply on merge, retire the old scripts; drop the old `192.168.1.1` nameserver from themis, delphi and pythia | Done |
| 14 | Action log for the audit trail | Done |
| 15 | Runbook engine in shadow mode | Done: shadowed until 16 December 2026, then taken live with task 16 |
| 16 | Runbooks go live | Live since 17 December 2026, all at once by the owner's decision (not one at a time): live rules, `/run` and `/runbooks` for the service desk, the `runbook_target` role on each host a rule names. `runbooks/CLAUDE.md` |
| 17 | The responder gains authority to act | Live since 17 December 2026 as a service desk (`servicedesk/CLAUDE.md`): every alert becomes a GLPI ticket and goes line 1 (exact runbook rule, or a small model choosing among the engine's runbooks for that host), line 2 (the responder, which may name a runbook) and line 3 (the owner, pushed to the phone). Grafana sends it every alert. lexie's half is person-run, `ci.yml --limit lexie` |
| 18 | Weekly email | Done 11 Nov 2026: on lexie, interpreted by Claude; "needs attention" goes to the service desk as tickets (one per issue) – `estate-report/CLAUDE.md`. A fix the responder proposes becomes a PR from responder-bot's fork, which CI never runs until a person pushes it to origin – `responder/CLAUDE.md` invariant 9. The old ruby report is retired after a week in parallel |
| 19 | Off-site copy of critical backups | Done: restic to Hetzner, first run 10 November 2026, `offsite/CLAUDE.md` |
| 20 | Hands-off soak period: 30 days; each unplanned intervention adds 7; material changes approved by the owner do not count against it | Planned, starts after 16, 17, 18 and 22 |
| 21 | Human takeover drill | |
| 22 | Unattended security updates and reboots for lenora, ruby and jennie | Done 12 Nov 2026: updates were already unattended; `homelab-security-reboot` reboots under the conditions above – `apt/CLAUDE.md`, "Security reboots". One shadow night (ruby and jennie would have rebooted for their kernel, lenora needed none), then live on all three |

## Cost

The transition from AI-custom-managed to standard-autonomous-managed – the work of
9 to 11 November 2026 – cost **$73.96** in one Claude Code session,
as `/cost` reported it at the end:

| | |
|---|---|
| Total cost | $73.96 |
| API time | 3 h 2 min 37 s |
| Wall-clock time | 2 d 22 h 14 min |
| Code changes | 5,350 lines added, 114 removed |
| claude-opus-5-5 | 32.0k input, 1.1M output, 158.8M cache read, 2.6M cache write – $73.84 |
| claude-haiku-5-5 | 189.0k input, 17.1k output, 9 web searches – $0.12 |
| Prompt cache | 713 requests, 98% of input tokens from cache |

It excludes the Claude runs the lab makes itself: the responder and the weekly report.

A service deployed on top of it records its own cost in its `CLAUDE.md`: GLPI,
$22.13 (`glpi/CLAUDE.md`, "Cost").

## Using it

```sh
scripts/verify.sh                                # tools, config and reach; changes nothing

cd ansible                                       # ansible must run from here
ansible fleet -m ansible.builtin.ping
ansible-inventory --graph
ansible-playbook fleet.yml --limit '!hermes' --check --diff   # what would change
ansible-playbook fleet.yml --limit '!hermes'                   # apply
ansible-playbook enrol.yml --limit <host>                      # certificate for a host
ansible-playbook ca.yml --check --diff                         # the CA on pistis; a person runs this
ansible-playbook monitoring.yml --check --diff                 # Prometheus, Loki, Grafana; a person runs this until task 13
ansible-playbook dns.yml --check --diff                        # pythia, then delphi, then themis; a person runs this until task 13
ansible-playbook apps.yml --check --diff                       # Jellyfin, Navidrome, moby, GLPI, Forgejo; a person runs this until task 13
ansible-playbook platform.yml --limit '!hermes' --check --diff # lenora, metis; hermes when a lab has it running
ansible-playbook ci.yml --check --diff                         # lexie's and talos's runners, the responder; always a person
ansible-playbook -i inventory/outside.yml outside.yml --ask-become-pass --check --diff --limit jennie  # then ruby; always a person, and log in first: see outside.yml
../../router/scripts/check.sh                                  # the live router against the settings the lab needs; read-only
```

A role that installs more than a file or two includes `install_files`, which reads them
all in one call and copies only what differs; a loop over `copy` costs two calls a file,
about 1.5 s on ruby.

`fleet.yml` is the baseline on every host, and a run on a healthy fleet changes
nothing. For a new host: add it to `FLEET`, then run `enrol.yml` and `fleet.yml`
limited to it, then `ca.yml` so its name becomes protected. A new host whose
`FLEET` line carries an extra name that is not a lab address – a public name
like `itsm.sogode.com` – needs `ca.yml` *first*: talos's restricted minter
refuses such a name until pistis lists it. hermes is off unless a lab is running, so
leave it out of the run while it is off. sally is not in `FLEET`, by design.

| Path | Holds |
|---|---|
| `versions.env` | The tool versions in use; `verify.sh` fails on a mismatch |
| `tofu/` | OpenTofu configuration; no resources until task 5 |
| `ansible/inventory/fleet.py` | Inventory read from `FLEET` in `ca/scripts/enrol.sh` |
| `ansible/known_hosts` | Pinned ed25519 host keys, by address |
| `secrets/manifest` | Which secrets exist and where each is written locally; names only |
| `scripts/vault.py` | Moves secrets between Bitwarden and the local files |
| `scripts/install-bws.sh` | Installs the pinned `bws`, checksum verified |
| `scripts/ci-checks.sh` | The checks every push must pass; runnable by hand |

## OpenTofu

`tofu/guests.tf` describes every guest but the disposable `9xxx` lab VMs. State is
in the `tofu_state` database on forgejo, encrypted; `scripts/state-db.sh` builds
that database. Always run OpenTofu through `scripts/tofu.sh`, which supplies the
state connection and the Proxmox token.

```sh
scripts/tofu.sh init
scripts/tofu.sh plan
```

The token can only read until task 13, so nothing here can change a guest yet.
Every push runs the plan on `talos` and fails if a guest differs from `guests.tf`.

Each guest's `description` (the Proxmox notes) names the guest and carries the URL of
every web page it serves, admin pages included – add one when a service gains a UI.

To bring in a new guest, read-only, with `<type>` being `container` or `vm`:

```sh
cat > tofu/import.tf <<EOT
import {
  to = proxmox_virtual_environment_<type>.<name>
  id = "lenora/<vmid>"
}
EOT
scripts/tofu.sh plan -generate-config-out=generated.tf
```

Move the block from `generated.tf` into `guests.tf`. Remove lines set to `null`
or `""`, and `units = 0`, `servers = []` and `mac_addresses`. For a container add
`template_file_id` under `operating_system`. Copy the `lifecycle` block from a
guest of the same kind, including `prevent_destroy`. Run `scripts/tofu.sh plan`
until it reads "1 to import, 0 to add, 0 to change", apply, and delete `import.tf`.
Give it a `pool_id` of Infrastructure, Production or Non-Production: that is what
puts it in the nightly backups to sally.

## Adding or changing a VM or container

Everything lands by pull request. OpenTofu makes the guest, Ansible configures it,
and the runners apply both on merge – nothing is created or edited by hand in
Proxmox. Read the "Container defaults" and "Pools, IDs and addresses" sections of
the top-level `CLAUDE.md` first: they hold the conventions this relies on.

### Adding a guest

1. **Reserve the address.** On the router, add a DHCP reservation keyed by MAC,
   below .100 and within the pool's range, before the guest first starts. A person
   does this. Choose the MAC now and set it in `guests.tf`, so the reservation and
   the guest's SLAAC address are known in advance.
2. **Describe it in `tofu/guests.tf`.** Copy the `glpi` container (the first guest
   born in OpenTofu) or, for a VM, a `proxmox_virtual_environment_vm` of similar
   shape. Set `vm_id` and `pool_id` from the pool table, `datastore_id = "ssdpool"`,
   `ip_config` to `dhcp`, the fixed `mac_address`, and keep `prevent_destroy`. The
   `pool_id` is also what puts it in the nightly backup to sally. Include talos's
   restricted deploy key in `user_account.keys`, so apply-on-merge can reach it from
   its first boot.
3. **Add its records.** A and PTR records in `dns/pythia/var/lib/powerdns/zones/`,
   with both serials bumped; `apply.sh` runs `dns.yml` on merge.
4. **Add it to `FLEET`** in `ca/scripts/enrol.sh`. A change to `FLEET` runs
   `enrol.yml` on merge. If the line carries a public name, a person runs `ca.yml`
   first, as above.
5. **Pin its host key** in `ansible/known_hosts`, read through Proxmox as under
   "Host keys" below.
6. **Give it a role.** Add `infra/ansible/roles/<name>/`, sourcing files from
   `<service>/root/`, and list the host in the playbook that matches its trust
   boundary (`apps.yml`, `monitoring.yml`, `dns.yml`, and so on). Check that
   `scripts/apply.sh` runs that playbook for the role's sources; if the host is one
   of those out of its reach, name the person-run playbook in the PR instead.
7. **Monitor it** in the same change: a `node` and an `alloy` target in
   `prometheus/root/etc/prometheus/prometheus.yml`, plus any service job and alert.
8. **Document it** in the service's `CLAUDE.md`, and add a task row or a line under
   "Where it stands" here if it is part of the programme.

Land it as under "Landing a change". Once the PR is merged,
`tofu-apply.sh` creates the guest and `apply.sh` configures it. If the guest exposes
a service or touches an outward-facing path, the PR waits for a person.

### Changing a guest

- **Its Proxmox settings** (cores, memory, disk size, NIC, pool, onboot): edit its
  block in `guests.tf`. Run `scripts/tofu.sh plan` first and expect only the change
  you meant. A merge applies it through `tofu-apply.sh`.
- **A destroy or replace** is refused by `tofu-apply.sh`, so a person runs
  `scripts/tofu.sh apply` for it. Check the plan names what you expect, and that a
  backup of the guest has succeeded first. `prevent_destroy` stays on, and is
  lifted only for that run.
- **Drift:** a guest changed by hand is reported, not overwritten. Either put the
  change in `guests.tf` or revert it in Proxmox.
- **What is on it:** edit the role or the files under `<service>/root/`. Run
  `ansible-playbook <playbook>.yml --limit <host> --check --diff` to see the effect;
  the merge applies it.
- **After a rebuild,** the host key changes: replace its line in
  `ansible/known_hosts`. Keep the MAC, or the router reservation, the certificate
  addresses and any by-MAC DNS exemption stop matching.

### Bringing in a guest that already exists

Use the import steps above, then follow steps 3 to 8 for whatever it lacks.

## Host keys

Ansible refuses any host whose key is not in `ansible/known_hosts`. After a
rebuild, read the new key through Proxmox rather than over the network, so the
network is not what vouches for it, then replace that host's line:

```sh
ssh root@lenora.home pct exec <ctid> -- cat /etc/ssh/ssh_host_ed25519_key.pub
ssh root@lenora.home qm guest exec <vmid> -- cat /etc/ssh/ssh_host_ed25519_key.pub
```

## Repo layout, and why

The repo is split two ways on purpose. Each service has its own top-level
directory – what is on the host (`<service>/root/`, mirroring its filesystem), its
`CLAUDE.md` and its checks. `infra/` holds only what ties them together: the
roles, the playbooks, the inventory, OpenTofu, the apply and CI scripts, and the
secrets manifest. A role sources its files from the service's directory, so a
service's configuration has one home, and the way it reaches a host has another.

Moving the Ansible and OpenTofu into the services' directories was weighed and
rejected on 12 November 2026:

- **Playbooks follow the trust boundary, not the service.** Which playbook a
  role is in says who may apply it – the runner, or a person for pistis,
  lenora, talos, lexie, ruby and jennie – and in what order: Forgejo last,
  because it carries the CI checking the change; Prometheus before Loki before
  Grafana. `scripts/apply.sh` is the one place that says what the runner may
  touch. Spread across the services, that would need a registry built back up
  to drive it.
- **Services and hosts are not one-to-one.** lexie carries the responder, the
  runner, the runbook engine, the weekly report and the code scanning poller;
  moby carries every Docker stack. An OpenTofu guest is a Proxmox object, not a
  service, and several services have no Ansible or OpenTofu at all (the router's).
- **One OpenTofu state is the simplest thing that works.** One provider, one
  plan, one lock, one no-change baseline. A state per service means a loop of
  plans and a `removed` plus `import` for every guest, because `moved` cannot
  cross states.
- **A `common/` would become `infra/` again.** The fleet roles run on every host,
  and the inventory, `ansible.cfg`, `known_hosts`, `versions.env`, the scripts
  and the manifest belong to no single service.
- **Ansible collections are for sharing versioned content between repos.** With
  one repo and one consumer they add a `galaxy.yml`, an `ansible_collections/`
  tree, fully-qualified names and an install step, and nothing to version.
  `roles_path` can list more than one directory if a role should ever live
  beside its service.
- **`dns/ansible/`** – zone data with its own `ansible.cfg` and inventory, kept
  from before this programme – shows what per-service Ansible costs: a second
  config and inventory to keep in step.

Revisit if the estate gains tenants with separate owners or trust levels. Then
the tenant, not the service, becomes the boundary: its own playbooks, inventory,
OpenTofu state, runner reach and secrets project – which is a split by tenant,
not by service.

## Where the code lives

Forgejo's private `peet/homelab` is the primary. Every push runs
`.forgejo/workflows/checks.yml` on `talos`, and a passing run on `main` publishes
to GitHub, which is public; ruby and jennie pull from there. A finding from the
secret scan stops publication. If it is a false positive, add it to
`.gitleaksignore`; if it is real, rotate the secret and rewrite the commit.
`talos/CLAUDE.md` covers the runner.

## Secrets

Bitwarden Secrets Manager holds every secret. `~/projects/homelab-private` and
the gitignored files named in `secrets/manifest` are a cache of it, in the
layout the deploy scripts read, so they can be deleted and rebuilt.

| Project | Holds | Who gets a token |
|---|---|---|
| `homelab` | Service credentials | A person's laptop; later the deploy runner |
| `homelab-restricted` | CA, WireGuard and Orange credentials | A person's laptop only, never automation |

The root CA key is in the owner's Bitwarden vault and nowhere else;
`ca/README.md` says how to use it. No agent or automated account other than the
deploy runner ever holds a token.

### Setting up a computer

For a second Mac, a replacement laptop, or taking the lab over. Nothing is copied
between computers: each one rebuilds `~/projects/homelab-private` from Bitwarden.
The installer supports Apple Silicon Macs and x86_64 Linux. `pull` also writes
the intermediate CA key, so use only a computer you fully trust, with disk
encryption on, and keep the files out of iCloud, Dropbox and Git.

1. If another computer already holds the secrets, run `scripts/vault.py verify`
   there first. Import anything it has that Bitwarden lacks.
2. In Secrets Manager, create an access token for the new computer, on a machine
   account with access to both projects. One token per computer, so that one can
   be revoked alone. This needs a Bitwarden account in the organisation.
3. On the LAN or the VPN, with the computer's SSH key added to Forgejo:

   ```sh
   git clone git@git.sogode.com:peet/homelab.git ~/projects/homelab
   cd ~/projects/homelab/infra
   scripts/install-bws.sh            # into ~/.local/bin, which must be on PATH
   ```

4. Store the token: on a Mac in the keychain, as below. On Linux, set it for the
   current shell without it reaching the history:

   ```sh
   read -rs BWS_ACCESS_TOKEN && export BWS_ACCESS_TOKEN
   ```

5. Fetch the secrets:

   ```sh
   scripts/vault.py pull             # rebuild every local file, mode 600
   scripts/vault.py verify           # names only; exits non-zero on any difference
   ```

If a computer is lost, revoke its token and rotate the secrets it held: the files
on its disk outlive the token.

### The token in the macOS keychain

`vault.py` reads the token from the login keychain when `BWS_ACCESS_TOKEN` is not
set. Add it once per Mac:

```sh
security add-generic-password -a "$USER" -s homelab-bws -T "" -w
```

Keep `-w` last and without a value: `security` then prompts for the token, twice,
so it never reaches the shell history. `-T ""` trusts no application, so macOS
asks before every read. Choose **Allow** each time, never **Always Allow**, or
anything running as you could read the token unasked.

To replace the token, or to undo an Always Allow, delete the item and add it again:

```sh
security delete-generic-password -s homelab-bws
```

### Keeping computers in step

Bitwarden is the only link between them, and `vault.py` does not merge:

- **Pull before you edit.** `import` uploads every value that differs, so from an
  out-of-date computer it puts old secrets back. Naming the keys, as in
  `scripts/vault.py import grafana/HA_WEBHOOK_ID`, limits it to those.
- **Import before you pull.** `pull` overwrites local changes that were not
  imported.
- **After a change**, run `git pull`, for the manifest, and `scripts/vault.py pull`
  on the other computers.

### Rules

- A name must be unique within its project: Bitwarden allows duplicates, and
  `vault.py` stops rather than guess.
- A value can be at most 25,000 characters, so text only. Binary files such as
  router backups do not belong here.
- `pull` rewrites env files without their comments. Keep explanations in the
  repo, not beside the values.
- Fetching needs the WAN. Running services hold their own copies, so an outage
  only stops a deploy that has to fetch a new value.

### Adding or changing a secret

Put the value in the local file, then run `scripts/vault.py import`. It changes
only what differs and reads every value back.

A **new** secret goes into Bitwarden *before* its manifest line reaches `main`:
`pull` refuses to write anything while the manifest names a secret Bitwarden
lacks, so merging first breaks `pull` on every machine until someone imports it.
Write the local file, add the manifest line on the branch, and import just that
key, which needs no other local file:

```sh
scripts/vault.py import daedalus/ADMIN_PASSWORD
```

Then merge.

### Rotating a secret

Change it at its origin, update the local file, run `scripts/vault.py import`,
then run what consumes it. Rows marked *person* are outward-facing or need
access the automation does not have.

| Secrets | Origin | Then run |
|---|---|---|
| `dns/*` | Generate new; `DNSDIST_API_KEY_HASHED` is derived from `DNSDIST_API_KEY` | `infra/ansible/dns.yml` |
| `hermes/API_KEY` | mailcow admin | `hermes/scripts/deploy.sh` |
| `forgejo/SMTP_PASSWD` | Mailbox on ruby – *person* | `infra/ansible/apps.yml` |
| `forgejo/RUNNER_LEXIE_SECRET` | Generate 40 hex characters | `infra/ansible/apps.yml`, then `infra/ansible/ci.yml` |
| `grafana-admin/GRAFANA_PASSWORD` | Grafana | `infra/ansible/monitoring.yml` |
| `grafana/GRAFANA_TOKEN` | New token on Grafana's `claude-readonly` service account, then delete the old | `infra/ansible/ci.yml` (lexie) |
| `grafana/HA_WEBHOOK_ID`, `responder/HA_WEBHOOK_ID` | Home Assistant automation | `infra/ansible/monitoring.yml`, `infra/ansible/ci.yml` |
| `grafana/HEALTHCHECKS_PING_URL` | Healthchecks.io – *person* | `infra/ansible/monitoring.yml` |
| `responder/RESPONDER_TOKEN` | Generate new | `infra/ansible/ci.yml` |
| `servicedesk/L2_API_KEY` | New key in the responder's capped Console workspace, then revoke the old – *person* | `infra/ansible/ci.yml` (lexie) |
| `servicedesk/L1_API_KEY` | New key in the first-level desk's capped Console workspace – *person* | `infra/ansible/ci.yml` (lexie) |
| `responder/DESK_TOKEN` | Generate new | `infra/ansible/ci.yml` (lexie), and `infra/ansible/monitoring.yml` once Grafana's route to the desk exists |
| `n8n/SMTP_PASSWD`, `n8n-sogode/SMTP_PASSWD` | Mailbox on ruby – *person* | `infra/ansible/apps.yml` |
| `glpi/MAIL_PASSWORD` | Mailbox `helpdesk@itsm.sogode.com` on ruby – *person* | `infra/ansible/deploy-access.yml`, then a merge touching `glpi/` or `apps.yml` |
| `glpi/ADMIN_PASSWORD` | Generate new; used only when `peet` is created in GLPI | Nothing afterwards: GLPI holds it (`glpi/CLAUDE.md` invariant 2) |
| `cal/EMAIL_SERVER_PASSWORD` | Mailbox `bookings@cal.sogode.com` on ruby – *person* | `infra/ansible/outside.yml --limit ruby` |
| `cal/MS_GRAPH_*` | The app registration in Entra; its secret expires – *person* | `infra/ansible/outside.yml --limit ruby` |
| `jobsearch/*` | n8n, Forgejo or Anthropic console, or the mailbox on ruby – *person* | `infra/ansible/ci.yml` |
| `esp32/kitchen-api-key` | ESPHome config | Reflash the device |
| `offsite-ruby/AWS_*` | An S3 key in ruby's own Hetzner project – *person* | `infra/ansible/outside.yml --limit ruby` |
| `ca/*` | `ca/README.md` – *person* | `infra/ansible/ca.yml` |
| `wireguard/*` | `wireguard/README.md` – *person* | Install on the router, ruby and jennie |
| `router/ORANGE_*` | Orange – *person* | `router/ORANGE.md` |
