# Service desk

A program on **lexie**, as its own `service-desk` account on `:9097`, that turns every
Grafana alert into a GLPI ticket and works it through three lines: an exact runbook or a
small model (line 1), the responder's investigation (line 2), then the owner (line 3).
GLPI is the record people see; the program holds only fingerprints, ticket ids, attempts
and the spool. `root/` mirrors lexie's filesystem, `infra/ansible/roles/servicedesk`
installs it from `ci.yml` (a person runs `ci.yml --limit lexie`), `scripts/verify.sh`
checks it live, and `tests/` run in CI.

What line 1 sends to the supplier of its model, and on what terms, is in `infra/README.md`,
"Data and the model".

## What it serves

TLS off the lab certificate and `Authorization: Bearer <DESK_TOKEN>` for both:

- `POST /alert` – Grafana's webhook payload, firing and resolved, plus the weekly
  report's `Weekly report` alerts. Answers 202 with `{"queued": n}` after writing the
  alerts to the spool; nothing is decided on the request. An alert labelled
  `heartbeat=true` becomes no ticket: the desk answers it with a check-in (below).
- `GET /health` – 200 while the three worker threads (intake, line 1, line 2) are alive.
- `POST /change/open`, `/change/note` and `/change/close` – a host's patch window (below). These take
  **the host's own token**, `sha256(PATCH_KEY:<host>)`, and not `DESK_TOKEN`; each is checked against the
  host named in the body, and a host not in `services.json` is refused as well.

## From alert to ticket

Each firing alert goes through these in order:

1. its fingerprint is on an open ticket: at most one followup an hour, and one a day once the
   owner has it, otherwise noted;
2. it was solved in the last 24 hours: reopen that ticket and start it **one line higher**
   than where it was solved;
3. its service or host depends (`depends_on`, `hosts`, `runs_on` in `glpi/services.json`,
   transitively) on a host with an open "Host down" ticket, or on a service whose open
   ticket is critical, opened in the last 10 minutes: join it, as a symptom of that incident;
4. else a ticket of its own after a **2-minute settle**. If it resolves meanwhile it
   is created and solved as "cleared by itself", with no AI.

**One alert, one ticket** (since 24 December 2026; until then one title within ten minutes
was one ticket, so "Reboot required" for lenora and metis shared one and neither could be
solved without the other). The same rule firing on two hosts, or for two units on one host,
is two tickets: each has its own host, service, service level, runbooks and proof of resolve.
Each says which others were opened for the same alert within ten minutes ("At about the same
time, each with its own ticket: …", with the ticket number where GLPI has given one), and
lines 1 and 2 are told too, because they may share a cause. They are not GLPI child tickets:
GLPI 11.0.13's API 2.3 has a schema for ticket links (`Ticket_Ticket`) and no route. Only
rule 3 puts a second alert on a ticket, because there it is a symptom and not a fault of its
own. A shared cause that outlives its incidents is a GLPI problem: the desk notes one for an alert
that keeps coming back ("Problems" below), and a person opens any other.

**A dependant that arrives first folds in.** Grafana sends a burst in no useful order, so a
guest's "Host down" can arrive before lenora's and get a ticket of its own. When a ticket's
settle ends and GLPI does not have it yet, rule 3 is asked again: if every alert on it now
depends on one other ticket's, it goes onto that ticket and is never made. A ticket GLPI has
is never moved.

Joining adds a followup naming the alert, and a burst of joins inside a minute is one
followup. The ticket is titled `<alert title> – <host or service>`, with `(<unit>)` after it
when the alert names one, carries `Service:` and
`Host:` lines (a GLPI rule links the appliance by the first), the external id
`grafana:<fingerprint>`, request type Monitoring, a category from `/etc/service-desk/alerts.json`
(Monitoring when an alert is missing; `tests/test_alerts.py` fails when a Grafana rule is),
and an SLA and urgency from the alert's severity and the service's criticality: critical ->
Critical; warning on a critical service -> High, on a high one -> Medium, else Low.

## The lines

The group on the ticket shows the line; each step adds a followup in plain English, and the
AI's notes are private.

1. **Rule, else AI.** For **every firing alert on the ticket** (one that took in its
   dependants carries several) a runbook on the engine whose `alert` is its title and whose hosts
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
2. **Investigate.** `POST /investigate` on the responder with the ticket text, line 1's notes,
   what the owner wrote on the ticket, the notes kept from earlier tickets on its application
   ("The agent's own view") and the engine's full runbook list. Every ticket that gets here is investigated: the limit
   of six a day went on 24 December 2026, because a ticket past it reached the owner with
   nothing looked into. They run one at a time, each capped by the responder at $0.50 and ten
   minutes, so a long queue waits rather than costs more per ticket, and the total is bounded
   by the monthly cap on the Console workspace. `DESK_INVESTIGATIONS_PER_DAY` still sets a
   daily limit if one is wanted, beyond which a ticket goes to line 3 with a note. If the
   responder names a runbook the engine
   runs it as line `2`, with the same wait. Otherwise its finding goes on the ticket.
3. **The owner.** Group `Line 3 – Owner` and user `peet`, the AI groups removed, a followup a
   person can act on (what is wrong, evidence, what was tried, what next, and where line 2 named a
   runbook, what that is and whether it ran), and **one** push to
   the phone through Home Assistant's Grafana webhook, titled `🔧 <ticket title>`, ending with
   the ticket's address.

An unreachable engine or responder moves the ticket up a line with a note. A runbook runs
once per ticket.

**Waiting on a third party.** Line 2's verdict can be `waiting`: only someone outside the lab can
clear the alert – OVH's missing backups were tickets 16 and 18. The ticket is then the owner's as on
line 3, but **pending** in GLPI, with the finding and one push titled `⏳ <ticket title>`, and it is
solved by its resolve like any other, pending or not. What the owner writes on it still keeps it
open (invariant 2). Only an alert ticket waits: one a person raised resolves by nothing, so there the
verdict is an ordinary finding.

**What the owner wrote goes with it.** Whenever line 2 is given a ticket, the desk sends the owner's own
followups on it, the last six, oldest first (`owner` in what it sends; `responder/CLAUDE.md`). On ticket 51,
28 December 2026, the owner wrote what they had cleared from a disk and gave the ticket to line 2 again,
which then put the drop down to Prometheus "on its own": it had not been shown the note. Nobody else's
followups are sent, and none of the desk's private notes.

**A runbook in a finding is said for what it is.** The same ticket's first finding began "Run `free-disk` on
prometheus". The desk had not run it, the hand-over did not say it was a runbook, and the owner looked for
a program of that name on the host. Now the hand-over has a line "The runbook:" whenever line 2 named one:
that it is a rule of the runbook engine and not a command on the host, and whether it has run, did not end
well, has not run, or waits for an approval, with the change. "What to do next" follows from that and no
longer repeats the finding's first line. To have one run yourself: "Asking for a runbook yourself" below.

**"Still firing" once a day.** Grafana repeats a firing alert every four hours, and each repeat was a
followup: ticket 16 got nine in a day and a half. Once the owner has the ticket it is one a day; on
lines 1 and 2 it stays at most one an hour.

## How a ticket is worked

One page says it, for every line and for a person: `responder/root/etc/responder/working.md`. Line 2, the planning
agent and the agent that carries requests out are each given it as part of their instructions
(`responder/CLAUDE.md`, "How a ticket is worked: one page"), and it is what the owner follows on line 3: read
what is on the ticket, look in the records and the repository before asking anyone, make a change the one way
changes are made, and write down what was done and how sure you are. Line 1 is not given it: it has no tools
and chooses among what it is offered. When a line gets a ticket wrong, what it lacked is found first, and its
prompt changes only if the gap was its own (there, "A miss is traced to its gap first").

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
   no-action verdict solves them, anything else goes to line 3. A runbook line 2 names for one is
   run as for any alert (since 29 December 2026), and the ticket then goes to line 3 with what the
   runbook reported, since nothing proves it solved. Each issue of the report is
   its own ticket, naming the others from that report, with the host where the report knows
   it (`estate-report/CLAUDE.md`).
3. **A ticket nobody raised from an alert is solved by the program only on a closed change.** Once
   no change tied to it is still open and one is closed, the work it asked for was approved, carried
   out and shown applied, and the desk solves it naming that change ("Tickets follow their changes"
   below). Nothing else solves one. The desk polls
   GLPI every minute for new tickets that are not its own (mailed or hand-opened), runs line 1
   (a category and a summary, no runbook), line 2, and always ends on line 3 with the
   findings. If the owner assigns any ticket to the Line 1 or Line 2 group it runs that line;
   a ticket with `peet` already assigned is left alone unless they do. Assigned is the word:
   being a ticket's requester is not taking it. Until 25 December 2026 any role counted, so
   every ticket the owner raised was left alone and nobody looked at it. A ticket assigned to
   `homelab-agent` gets a plan instead ("Planning a request" below), and where the agent carries
   requests out, a ticket line 1 reads as a request goes to it and never to line 2 ("Carrying a
   request out"). Tickets that were open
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
7. **No privilege.** The account has no sudo and no SSH key that a host accepts; the engine does the acting.
   Its one key is a deploy key for the repository of the agent's notes ("The agent's own view"). Its
   secrets are in `/etc/service-desk/service-desk.env` and GLPI's login in
   `/etc/service-desk/glpi.json`, both root-only, the latter handed over by systemd's
   `LoadCredential`.

## Planning a request

Assign a ticket to `homelab-agent` and it gets an implementation plan. The account is only
something to assign to: nothing logs in as it, and the desk notices the assignment within a
minute, when the ticket is opened or later, whether the owner holds it or line 3 does.

1. The desk says on the ticket that the agent has it, and asks the responder (`POST /plan`)
   with the ticket as it reads now and everything written on it so far.
2. The responder runs Claude as it does for an investigation: read-only, the repository and
   `lab`, capped at **$0.50 and ten minutes a run**, with a prompt of its own
   (`responder/CLAUDE.md`, "`/plan`"). It answers a plan, questions, or that it cannot.
3. **A plan** becomes a change of its own, named after the ticket: the reason, the ticket's
   address, the files and any open questions in the description, and Impacts, Deployment
   plan, Backup plan and Checklist in GLPI's own fields ("The plans of a change" below), with
   the owner as requester and the ticket on its Tickets tab. Nobody is asked to approve it and
   it lists no pull request, so `change-merge` leaves it alone; its description says how a
   pull request is tied to it. **Questions** go on the ticket with what was found, and no
   change is opened. So does a reason why no plan could be written, or why the run did not
   finish (a timeout, the budget spent). Each says what the run cost.
4. Whatever came of it, the agent comes off the ticket, the owner and `Line 3 – Owner` go on,
   and the phone gets one push, titled `📝 <ticket title>`. Nothing on the estate is changed: a
   plan is for the owner to judge. The ticket is solved only when a change tied to it is closed
   ("Tickets follow their changes" below), the plan's own or the one a pull request brought.

**Again.** Answer its questions in a followup and assign the ticket to `homelab-agent` again:
that is a new run with its own $0.50, and it reads the answer. A new plan for a ticket whose
earlier change is still open rewrites that change; if that one was closed, refused or
cancelled it opens another.

**What bounds it.** The $0.50 is the responder's, for each run, and is not the desk's to
raise. A ticket is planned once for each time it is assigned: after a run the agent has to be
seen off the ticket before an assignment counts again, so a removal GLPI refuses cannot become
a run a minute. `DESK_PLANS_PER_DAY` (10 unless set) limits the runs in a day and 0 switches
the agent off; a ticket over the limit goes back to the owner saying so. The ticket's text is
untrusted and is fenced for the model; the plan it writes is escaped before it reaches GLPI,
and cannot add the line `change-merge` reads a change's pull request from. If GLPI is
unreadable when a plan is due, nothing is spent and it is tried again five minutes later. If
GLPI will not take the change, the whole plan goes on the ticket as a followup; if it takes
the change and not the plan fields, the plan stays in the change's description.

Without `agent_user` in `glpi.json` (the `glpi` role writes it) nothing is planned.

## Carrying a request out

With `DESK_IMPLEMENT_MODE` set (`servicedesk_implement_mode`), the agent does not stop at a plan:
it writes the change itself, and the owner's part is to approve it (decided 25 December 2026).

1. **A request finds the agent by itself.** Line 1 says of every ticket a person raised whether
   it is an incident or a request. An incident goes to line 2 as before. A request is assigned
   to `homelab-agent` by the desk, which says so on the ticket; line 2 does not see it.
   Assigning a ticket to the agent by hand still works, as it always did.
2. **The responder carries it out** (`POST /implement`; `responder/CLAUDE.md`): Claude edits a
   scratch copy of the repository, the responder takes the patch, and `responder-pr` opens a
   pull request from responder-bot's fork, with the plan under its own headings and the line
   `Ticket: <number>`. Each run is capped at **$2.00 and twenty minutes**.
3. **The ticket is told** what was written and how much it changes, the owner and
   `Line 3 – Owner` go on, and the phone gets one 📝 push. The desk opens no change of its own:
   `change-merge` opens one for the pull request, ties it to the ticket and says so there. When
   that change is closed the ticket is solved ("Tickets follow their changes").
4. **Questions** go on the ticket, and **the requester's answer starts the agent again** without
   anyone assigning it: the desk counts the followups that are not its own when the questions
   are put, and a higher count is an answer. A word written on a ticket the agent asked nothing
   of starts nothing.
5. **A change the repository cannot make** – a setting on the router, a step in a web console –
   is still a plan, filed as a change as in "Planning a request". Something that changes
   nothing (a look, a decision, a word with a third party) is neither: the agent says what the
   owner should look at, and no change is opened. Change 8 of 25 December was one of those.
6. **What the agent cannot make a change of goes to line 2**, whoever gave it the ticket.
   A request can be for an act and not for a change – "restart Grafana" was tickets 24 and 30,
   on 26 December, which the owner raised and gave to the agent, and which ended there. Line 2
   investigates with what the agent found, and may propose a runbook for the owner's approval
   ("A runbook that waits for your approval"). Once for a ticket, and with no push of its own:
   line 2 ends on the owner as it always does.

**Line 2 is told when a person raised the ticket** (`"asked": true` in what the desk sends, for every
ticket that did not come from an alert), and the responder then instructs it to name a runbook that
does what is asked even where it finds no fault: the owner decides, by approving or refusing, and
line 2's finding is what they decide on. Left to its usual rule – name a runbook only as the fix –
it answered ticket 30 with "Grafana doesn't need a restart. I'm not naming the runbook." It is the
desk that says so and never the ticket's text, and all it can lead to is a change that asks the owner.

**The two modes.** `shadow` is how it shipped: the agent writes the change, the desk shows it on
the ticket in a private note, cut at 20,000 characters, and nothing is handed on for a pull
request. `live` hands it on, and is what it is set to since 26 December 2026, after a shadow run
that wrote a file (ticket 31: one line of a dashboard, nothing outside the scratch copy, no tool
refused). Empty, the agent only plans, and only a ticket assigned to it.

**What bounds it.** The desk starts the agent on one ticket at most three times by itself
(the first run, then an answer or a refusal each time); after that it has to be assigned. `DESK_PLANS_PER_DAY` counts
these runs with the plans, `responder-pr` opens at most five pull requests a day, and the
responder's budget is its own. The request's text is fenced for the model, and what the model
writes reaches GLPI escaped and a pull request with the lines the programs read taken out.

**A pull request that never comes is said too.** The ticket is told its pull request is being opened
before `responder-pr`, another account, has tried. If no change in GLPI names the ticket a quarter of an
hour later, the desk says so on it, once, and that the agent can be assigned again. The first live
request, ticket 31 on 26 December 2026, was told twice that a pull request was coming while
`responder-pr` failed on an address Forgejo no longer had; only its journal and the phone knew.

**No check has run on a pull request the agent opens**: it comes from responder-bot's fork. Its
change asks the owner to approve the diff, and the approval is what has it pushed to origin, checked
on talos and merged ("Carried over on approval" below), as for any fix the responder proposes.

### What a ticket refers to

"Undo change #31" was ticket 32, on 26 December 2026. The agent cannot read GLPI, so it asked the
owner what #31 had changed, and after "it was pr #158" asked again for the diff. The answer was on
ticket 31 all along. So **the desk looks up what the owner names and sends it with the task**:

- A number after "ticket" or "change", or a bare `#31`, is looked up **as a ticket and as a change**:
  people write one for the other, and that #31 was a ticket whose change was 33. The agent is shown
  both and weighs which is meant. A number GLPI has neither for is said.
- A pull request (`pr #158`, `pull request 158`, its address) is looked up as the change that lists it.
- A ticket is shown with what it asked, the public followups (the last twelve), its solution and the
  changes tied to it; a change with its description and followups. `change-merge` writes the pull
  request and the merged commit on both, so the agent can go from there to `lab git show <commit>`
  (`responder/CLAUDE.md`).
- Three numbers and three pull requests at most for a run, each record cut at 3,500 characters.

**Only the owner's own words are followed**: the title and text of a ticket they are the requester
of, and what they wrote on it. A sender by mail does not get another ticket read out to them, and
the desk's own followups, which name changes all day, start nothing. Private notes are not shown.
What GLPI will not give is left out and holds no run up.

It goes to the planning agent, the agent that carries requests out, and line 2 for a ticket a
person raised. An alert ticket names nothing: its text is the alert's.

### Refused with a reason

A refusal is the owner's answer to the agent, so it goes back to it (decided 25 December 2026):

1. **Refuse the approval of the agent's change in GLPI and say why** in the approval's comment.
   `change-merge` closes the pull request, ends the change as refused and tells the ticket.
2. **The desk reads the refusal in GLPI itself** when it next looks at the ticket's changes, says on
   the ticket what was refused and why, and gives the ticket to the agent again.
3. **The agent amends, and does not start again.** The responder kept the change it wrote, puts it
   back into the scratch copy and tells the agent the owner refused it; the reason comes with the
   ticket. What it then writes is a new pull request with a change of its own, to approve or refuse.

A refusal with no comment gives the agent nothing to go on: the ticket is told nothing was changed
and stays the owner's, as does one refused after the desk's three runs for a ticket. Assigning it
to the agent by hand still amends. Only a change the agent wrote is taken up again; a pull request a
person opened is theirs.

**A refusal can take the request back.** "Changed my mind, it's good as it is. Cancel the change and the
request" was ticket 44, on 27 December 2026: the desk read it as a reason, scored the agent a miss, ran it
again and then line 2, and handed the ticket back with nothing to do. So before anything else the desk
asks line 1's model one thing about the owner's words: `amend` or `withdrawn`. On `withdrawn` nothing
more is run, the ticket is solved saying the owner withdrew it and that reopening it undoes that, and
what the lines said on it is left out of the scores. It is counted in
`service_desk_tickets_withdrawn_total` and not among the solved, since nobody solved anything. Unclear
words are `amend`, as is an answer that is none; while the model is away the refusal waits for the
next look, five minutes later, and nothing is said or run meanwhile.

**Failed checks do not go back to the agent.** The pull request is closed and the change cancelled
("Carried over on approval"), and the owner has the ticket: the agent cannot run the checks or read
the failed run's log, which Forgejo's API does not give out, so another run would be a guess.

## Runbooks under changes

Every runbook that acts on a host is a change in GLPI (decided 25 December 2026). The owner
approved the kind beforehand – the engine's list, each rule on the targets it names – so it is a
**standard change**, recorded once the runbook has run:

- named `Runbook: <rule> – <host>`, with the unit where there is one, in the category
  `Standard change > Runbook action` (`runbook_category` in `glpi.json`);
- its description says which line ran it, for which ticket, what the rule does and how it ended,
  with the engine's action-log entry; the risk, how it was run, the way back and what to check go
  in GLPI's own fields ("The plans of a change" below);
- the owner is its requester and the ticket is on its Tickets tab;
- **closed** if the runbook succeeded, and **in review with `Line 3 – Owner`** if it failed.

### A runbook that waits for your approval

Some runbooks are not for running unasked: the engine's rules in `approval` mode
(`runbooks/CLAUDE.md`, "Rules that wait for an approval"). Line 1 is never offered one. **Line 2
may propose one**, for an alert ticket or for a ticket a person raised, and then:

1. The desk opens a **normal change** named `Runbook: <rule> – <host>`, whose description begins
   with the run exactly as the engine will look for it, `Runbook: <rule> on <host> (<unit>).`, made
   of the rule's own name and a target from the rule's list. Below it: the ticket, what the rule
   does and line 2's finding; the rule's own impact, way back and checks go in GLPI's fields.
2. It ties the change to the ticket, **asks the owner for approval by name**, says so on the ticket
   with the change's address, and gives the ticket to line 3 with the usual one push.
3. Each minute it looks at the change. **Approved**: it asks the engine for the run with the change's
   number, and the engine, which reads the approval in GLPI itself, runs it once. The change is
   closed if the runbook succeeded and put in review if it failed or the engine refused; both the
   change and the ticket say how it ended. An alert ticket is then solved by its resolve as ever;
   a ticket a person raised stays theirs to close.
   **A reboot pauses the guest's alerts.** For `reboot-guest` the desk silences the guest in Grafana
   just before it asks the engine, one silence for each label as a patch window does and never
   the heartbeat, for ten minutes at most. When the guest is back, shorter silences take over
   for two and a half minutes, since what Prometheus last scraped may be from before, and end
   by themselves. If the reboot failed, or the engine was away, the pause is lifted at once so
   nothing is hidden. If Grafana will not make the silences the reboot goes ahead: it was
   approved, and its alerts are then tickets like any other. The desk's tick waits for the
   engine while the guest reboots, up to four minutes.
4. **Refused**, or the change closed or cancelled by hand: nothing runs, and the ticket says so. If
   the ticket is solved before the answer comes, or a week passes with none, the desk cancels the
   change.

### Asking for a runbook yourself

There was no way to have a runbook run by hand under a change: the engine takes requests from the desk
alone, and on a ticket a person raised line 2 was offered only the rules in `approval` mode, so `free-disk`
could not be asked for at all. Since 29 December 2026 **a ticket is the way**:

1. Raise a ticket that says what you want run and where ("Run free-disk on prometheus"), and assign it to
   `Line 2 – Investigation`. Left unassigned it reaches line 2 too, by way of the agent, which first finds
   that it is no change to the repository ("Carrying a request out", 6).
2. Line 2 is offered every rule the engine would run, `live` or `approval`, and names the one that does
   what is asked. A rule in `shadow` is not offered.
3. The desk opens the change, asks you by name and gives you the ticket, exactly as above. **Nothing runs
   before your approval**, also for a rule that an alert would have run unasked: a ticket a person raised
   resolves by nothing, so nothing is run for it unasked.
4. On your approval the desk asks the engine for the run, once, with the change's number, which the action
   log's trigger then names. The change that asked is the record: closed if the runbook succeeded, in review
   if not. No second, standard change is made for it.

For a rule in `approval` mode the engine reads the approval in GLPI itself. For a `live` rule the engine asks
nothing, so the desk checks: every approval on the change accepted, and one of them asked of the owner by
name. Such a rule says no impact or way back of its own, so its change carries the plan every runbook's
standard change has.

It is asked once for a rule and target on a ticket. Nothing here acts without the owner: the desk
only opens a change and asks, and what it then passes to the engine is a number the engine checks
for itself. An engine that is away is asked again a minute later; a run GLPI could not be told of
is told on the next look, and is never asked of the engine twice.

One for each run that acted: a ticket whose two alerts each had a runbook has two. A run the
engine refused or only recorded in shadow acted on nothing and is no change, and neither is the
engine's own test (`noop`). The record goes through the ticket's outbox, so it never holds a
runbook up: GLPI being down delays it, and a change GLPI refuses is tried five times and dropped,
with the action log still holding the run. Without `runbook_category` nothing is recorded.

## Problems

An alert that is solved and comes back is being cleared, not fixed. **Three tickets solved for one alert
on one target in thirty days make a problem** (decided 25 December 2026). The target is the alert's title,
host, service and unit together, so the same rule on another host or unit is another count. However a
ticket was solved counts – by itself, by a runbook, on its resolve with the owner, or by hand – because
each is the fault going away with its cause still there. Not counted: a ticket solved before the desk first
ran with this, a `Weekly report` ticket, a ticket a person raised, and one whose alert carries the label
`synthetic="true"`, which `scripts/verify.sh` puts on every alert it sends.

`DESK_PROBLEMS_MODE` (`servicedesk_problems_mode`) says what happens then:

- **`shadow`**, which is how it ships: one line in the desk's journal, `problems (shadow): “…” was solved
  3 times in 30 days (tickets …)`, and `service_desk_problems_total{outcome="shadow"}`. Nothing is
  opened, and it says so again only after three more.
- **`live`**:
  1. a problem in GLPI named `Recurring: <ticket title>`, listing each ticket with when and how it was
     solved, in the ticket's category and at its urgency, with the owner as requester and
     `Line 3 – Owner` assigned;
  2. each of those tickets tied to it (its Tickets tab, through the classic API as for a change);
  3. **a ticket that asks for a lasting fix**, `Lasting fix: <ticket title>`: a request with the owner as
     requester, tied to the problem and assigned to `homelab-agent`. It is a ticket like any a person
     raises, so the desk takes it up on its next poll: the agent plans it or carries it out as its mode
     says, what it cannot make a change of goes to line 2, and it ends with the owner. With no agent,
     line 1 reads it.
- Empty: recurrence is left alone.

**While the problem is open**, a further ticket solved for the same target is tied to it, with a word on
the problem ("It came back. …"), and opens nothing new. **It is closed on evidence**: once the ticket that
asked for the fix is solved and thirty days have passed with no further ticket solved for that target, the
desk solves the problem and says why. A problem the owner solves or closes is over too, and the count
starts again after the last ticket that was on it.

**Nothing is written on the solved tickets**: GLPI can reopen a solved ticket that gets a followup, so the
tie is all they get. The question is asked through the ticket's outbox, behind its solution, so GLPI being
away delays the problem and a problem GLPI refuses is tried five times and let go; neither holds a solve
up. The problem is made once. Its requester, its ties and the ticket for the fix are each tried once and
logged where GLPI will not, so a problem can lack one of them.

What it can cost: one run of the agent for a problem, inside `DESK_PLANS_PER_DAY`, and one open problem
for a target at a time. The titles and solutions in the problem and the ticket come from alerts: they are
escaped for GLPI, and reach the agent fenced as any ticket's text does.

### A gap is a problem too

A line that falls short on one ticket is a miss. Three tickets on one application that fell short **for want of the
same kind of thing** are something to close, and no single ticket says so (decided 27 December 2026). The feedback
loop names what was missing each time it scores a recommendation `partial` or `miss` against the owner's words
("The feedback loop"): documentation, method, architecture, data, ownership, access or the agent itself. The desk
looks the scores over after each such score, and once when it starts:

- **Three tickets, one application, one kind of gap, thirty days.** The application is the ticket's service in
  `glpi/services.json`; a ticket that names none, as one a person raised does, counts under `general`. A ticket counts
  once for a gap, however many of its lines fell into it.
- **`live`**: a problem named `Gap: <application> – <gap>`, at low urgency, listing each ticket with which line fell
  short and what the owner knew that it lacked, with the owner as requester, `Line 3 – Owner` assigned and the
  tickets tied to it. **No ticket asks for a fix and the agent is given nothing**: what to do about a gap, and
  when, is the owner's to decide. A later ticket with the same gap is tied to the open problem with a word there
  ("Again. …").
- **`shadow`**: one line in the journal, `problems (shadow): 3 tickets on <application> fell short for want of the
  same kind of thing, <gap>, …`, and it says so again only after three more. What shadow noted counts again once
  the mode is `live`.
- **Only the owner ends it.** The desk never solves a gap's problem: nothing in its records proves a gap closed.
  Once the owner has solved or closed it the count starts again after the tickets that were on it.

It is the same switch as recurrence, `DESK_PROBLEMS_MODE`, and it needs the feedback loop on. Only a score a model
judged names a gap, so a refusal, a reopened ticket and line 1's own misses never count here. GLPI being away
delays it a quarter of an hour; a problem GLPI refuses is tried again with the next gap that is scored or when the
desk restarts, and the scores stand either way. `service_desk_problems_total` counts them as `gap-opened`,
`gap-joined` and `gap-shadow`. What a model wrote about a ticket reaches GLPI escaped.

**Not yet tried against the real GLPI**: making a problem, tying a ticket to it and solving it as the
`service-desk` account, whose profile the `glpi` role gives the right (see all, create, update). Try them
before `live`.

## Patch windows

`homelab-patch` on each host asks the desk for a window before it installs security updates, and
closes it when the host is back. The desk makes the window a standard change in GLPI, pauses that
host's alerts in Grafana for as long as the window is open, and resumes them only once Prometheus shows
the series it paused are up again.

- **Open** (`/change/open`). Refused with 409 while another window is open or verifying (`retry: true`),
  or for 12 hours after a failed or expired window (`retry: false`); with 429 after two windows from one
  host in a day, cancelled attempts included, so an outage cannot be retried all night; with 503 if GLPI,
  Grafana or Prometheus cannot be used, or no change category is configured. The desk takes the baseline,
  creates the GLPI change (`Security patching – <host>`, status Testing, category `change_category` from
  `glpi.json`), then makes the silences. If a silence is refused, the ones made are deleted, the change is
  set to Cancelled, and the host gets 503. The window ends 15 minutes after opening, or 30 with a reboot.
  The change's plan is in GLPI's own fields: the risk under Impacts, and the Deployment plan, Backup
  plan and Checklist, with the reason and packages left in the description ("The plans of a change"
  below). If GLPI will not take that, the whole plan stays in the description and the window opens
  all the same.
- **Note** (`/change/note`). A followup on the change.
- **Close** (`/change/close`). `succeeded` moves the change to verifying and keeps the pause. `failed`
  lifts the pause at once, adds the line 3 group and sets Review. Repeating a close changes nothing and
  returns the current state. A close after the window has ended is a late close: it adds a followup and
  leaves the change in Review. A close for another host's change is a 404.
- **Verify** (`tick()`). A verifying change is judged by its **baseline**: the `up` and `probe_success`
  series that were 1 when it opened, by full label set. Nothing is believed for the first 2½ minutes after
  the close, because Prometheus may still show what it scraped before the install. Then, once every one is 1 again, the pause is lifted,
  a followup says so, and the change is solved (status 6). If that has not happened ten minutes after
  the close, or by the window's end, whichever is later, it fails: Review, the missing series named, and
  the pause lifted.
- **Expiry** (`tick()`). With no close by the window's end: the pause is lifted, a followup says the
  host went silent, the line 3 group is added, the change is set to Review, and the state is `expired`.

**Silences** are one per label, since Alertmanager ANDs the matchers in a silence. For a host they match
`instance =~ <host>\.home(:.*)?`, then `role`, `subject`, `vantage`, `peer` and `host` equal to the host
name, then `service` matching the probes of services hosted only on that host. `role` is left out for
prometheus, because every blackbox probe carries `role=prometheus`. Lenora's window is one silence,
`alertname =~ ".+"`, because every guest goes down with it. **Every silence excludes the heartbeat**
(`heartbeat != "true"`): the check-in must keep coming while anything is paused. Lab-wide DNS probes
stay live: the DNS service is hosted on several servers, so it has no service silence, and a probe whose
`instance` is not `<host>.home` is not matched by name. tls probes carry `IP:port` and so match only
lenora's window. Silences end at the window's end on their own, so a failure to lift one is retried each
tick and is never fatal.

Everything is in the `changes` table, so a restart mid-window carries on, and what GLPI is told is a
queue on each change, so a GLPI outage delays it and loses nothing. Opening and closing run under one
lock, `changes_lock`, so two hosts cannot both be granted a window.

The environment (`/etc/service-desk/service-desk.env`) gets `PATCH_KEY`, `GRAFANA_URL` and
`GRAFANA_SILENCE_TOKEN`; `PROMETHEUS_URL` defaults to `https://prometheus.home:9090`. Without
`PATCH_KEY` every change call is 401, and without the Grafana token opening is 503. Nothing else is
affected by either. The Grafana token is the desk's own service account, `service-desk` (Editor), made
by the role the first time, since Grafana shows a token only once. The role keeps it in
`/etc/service-desk/grafana-token`, root-only, and only makes a new one if that file is missing.

## Merging on approval

`change-merge` on lexie opens a GLPI change for every pull request, and merges the pull request once
the owner has approved its change. It is a second program with its own `change-merge` account, not part of the desk,
because its Forgejo token can write to the repository the estate is deployed from: the desk reads
alert text and talks to models, and never sees that token. Nothing can ask it to merge. It reads
GLPI every minute and decides for itself.

**How to use it.** Open the pull request. Within a minute `change-merge` opens a change for it, named
after it, whose description begins with the line that ties the two together:

```
Pull request: https://git.sogode.com/peet/homelab/pulls/131
```

and it writes the change's address at the end of the pull request's description:

```
Change: https://itsm.sogode.com/front/change.form.php?id=4
```

It then says on the change what an approval will merge – the title, commit, files and line counts –
has the agent read the diff ("Advice from the agent" below) and then asks `peet` for approval: the request is
the last thing on the change before it is theirs. On the approval it merges with `rebase`, deletes the branch, says so on
the change and on the pull request, and follows the merge until the action log shows it applied
("Closing on evidence" below): the change is then closed, or left in review saying what it waits for.

A change written by hand works too, if both lines are there before `change-merge` looks: a pull request
that already names a change is not given another, and the approval is then asked by hand (Approvals,
of `peet` by name, not a group). A change that lists no pull request is not touched, so the desk's
patching changes are not.

### Every pull request has a change

No pull request in `peet/homelab` is without a change. There are two kinds:

- **Normal**, unless the pull request says otherwise: the owner is asked for approval, and the approval
  merges it.
- **Standard**: the pull request's description has the line `Change type: standard`. That is for a
  change that is not material (`infra/README.md`, "Changing main"), a kind the owner has approved
  beforehand. Nobody is asked, whoever opened the pull request merges it once its checks pass, and the
  change is filed under `Standard change > Routine repository change`. If the owner is asked by name
  and approves anyway, it is merged like any other.

**Its plans are filled**: how it lands (the approval or not, the merge, the runner, the hosts a
person applies), the way back (a revert by pull request) and what to check before and after, in the
change's Deployment plan, Backup plan and Checklist ("The plans of a change" below). A change written
by hand keeps whatever its author put there.

**The pull request can carry the plan itself.** A description with the headings `## Impact`,
`## Rollout` (or `Deployment plan`), `## Backout` (or `Backup plan`) and `## Checklist` gives the
change those sections in the author's words, each ahead of what `change-merge` writes for every pull
request; Impacts has nothing else. A description edited later rewrites them. The lines the programs
read (`Change:`, `Ticket:`, `Change type:`) are part of no plan.

**The pull request names the tickets it settles**, each on a line of its own: `Ticket: 17`, or the
ticket's address. The change is tied to each in GLPI (its Tickets tab), and each ticket is told when
the change is opened, merged, applied and closed, or cancelled. At most five, and a ticket that is
closed or not there is said on the change and left. The desk then solves a ticket someone raised
once its changes are closed – "Tickets follow their changes" below.

**The change follows its pull request**, whoever merges or closes it, and says who did. Merged: it
goes to Testing and is followed until the merge is shown applied, standard or not ("Closing on
evidence" below). Closed unmerged: the change is cancelled. This holds for a change written by hand
too, once the pull request names it.

A pull request merged before its change was opened – inside the first minute, or while `change-merge`
was stopped – still gets one, which says so. Those closed before `change-merge` first ran with this
are not gone back over. A draft and a pull request from a fork get a change like any other. Nobody
is asked about a draft until it is ready; one from a fork is in "Carried over on approval" below.

An open pull request can still end up with no open change: its change was refused, cancelled or closed
while it stayed open, or its `Change:` line names a change that does not list it. `change-merge` never
rewrites such a line. `change-merge-unrecorded` in `grafana/` warns after fifteen minutes; close the
pull request, reopen the change, or take the line out of the description, which gets it a new change.

**What it waits for, and says on the change once:** checks still running; checks failed; a branch
behind `main`, which it rebases once through Forgejo and then waits for the checks again; a merge
Forgejo refuses, tried again after 2, 4, 8 minutes and so on up to hourly. It never forces:
Forgejo's protection of `main` decides, so a branch that is stale or whose checks have not passed
does not land.

### Carried over on approval

A pull request from a fork has had no checks: `checks.yml` runs on a push to this repository, and
the runner takes no other. Until now a person pushed each of the responder's pull requests to origin
by hand. The owner's approval does it instead (decided 25 December 2026: approve, then check), for
the forks in `servicedesk_change_merge_forks`, which is responder-bot's alone, and under a change
`change-merge` opened itself:

1. The change says where the pull request comes from and that nothing has checked it, and the
   owner is asked in those words. The approval is what lets talos run that code with its reach, so
   the diff is read first. With the sandbox live ("Checked before you are asked" below) the checks
   have passed there before the owner is asked, and the words say so.
2. On the approval, `promote:pull-request` goes in the action log, the approved commit becomes the
   branch `agent/<number>-<its branch>` of this repository, and a pull request is opened for it
   with the same description. That is done through Forgejo's API: nothing is cloned, and none of
   it ever runs on lexie. The change lists the new pull request from then on, the fork's is
   closed, and the change and its tickets are told.
3. From there it is any approved pull request: its checks run, a branch behind `main` is rebased
   once, it is merged by commit and followed to its end. The approval carries over only if the
   new pull request's diff is the one that was approved; otherwise it is asked again.
4. **If the checks fail**, the pull request is closed, its branch deleted and the change
   cancelled, and its tickets are told. Nothing was merged.

5. **If the owner refuses**, with or without a reason, the fork's pull request is closed with the
   owner's words in a comment, the change ends as refused, and its tickets are told. Nothing was
   pushed. What the desk then does with a reason is in "Refused with a reason" above. A refusal that
   was not asked of the owner by name, or of an approval already spent on an earlier diff, closes nothing.

Never carried over, each said on the change and left for a person to push: a diff that changes
`.forgejo/` (the workflows decide what the runners run, and where), one too big to read or with
binary files, a fork that is not on the list, a change written by hand, and whatever a fork's
description says about being a standard change.

**`servicedesk_change_merge_promote: shadow`** switches it off: the change says what would be asked
and carried over, nobody is asked, and a person pushes the branch as they did before. It shipped
that way and is `live` now. The calls were tried on 26 December 2026 against a throwaway repository
with a real fork: a branch made from the commit of a fork's pull request, a pull request for it
with the same diff, the fork's closed, and the branch deleted again.

### Checked before you are asked

Approve, then check left the owner reading a diff nothing had run (decided 25 December 2026). Since
27 December 2026 a commit from a fork on the list is checked first, where it can reach nothing
(`servicedesk_change_merge_sandbox`, `CHANGE_MERGE_SANDBOX`):

1. `change-merge` starts the workflow `sandbox.yml` on `main` for the pull request and its commit
   (a dispatch through Forgejo's API). The workflow is always main's own; the commit is data.
2. On talos, `homelab-sandbox-checks` fetches the commit from this repository's own copy of the pull
   request, never from the fork, and runs `infra/scripts/ci-checks.sh` on it under bubblewrap: no
   network, no credentials, a read-only system and nothing of the runner's account (`talos/CLAUDE.md`).
3. The job leaves the status `sandbox / checks` on the commit, with the checks that failed by name,
   and `change-merge` says on the change what came of it, once for each commit.

What follows depends on the mode:

- **`live`**, which is how it runs, from the start: the owner saw no value in a shadow period here
  (27 December 2026). The owner is asked only once the checks have passed, and the request says so – what is
  left for them is whether it is the right change. **If they fail**, nobody is asked: the pull request
  is closed, the change ends as refused with `Checks failed before approval: …` in its description,
  and the desk gives the agent its next round with those words ("Refused with a reason" above: the same
  round, the same limit, and the feedback loop scores it a miss of the agent's own). A sandbox that
  could not run, could not be started or says nothing for thirty minutes is no verdict: the owner is
  asked in the old words, and the change says nothing has checked the commit.
- **`shadow`**: the result is said on the change and nothing else follows. The owner is asked at
  once, in the old words. It is there for finding out why the sandbox fails a commit that is sound.
- Empty: no sandbox, as before.

After the approval nothing changes: the commit is carried over, checked on talos with its reach, and
merged. The sandbox's status is on the same commit, so `change-merge` leaves it out when it reads
whether the checks passed: the sandbox's verdict never stops an approved merge.

What the agent learns from a failure is the names of the checks that failed, not their output: it
cannot run them itself. A change of the agent's that needs a new OpenTofu provider fails there too,
since the sandbox has only the providers main asks for.

**Tried on 27 December 2026 against a throwaway repository with a real fork**: a dispatch starts the
job from main for a commit of a fork's pull request, the job fetches that commit from the base
repository, and its own token may leave a status on it. **Not yet tried**: the sandbox itself on
talos, which needs `ci.yml --limit talos` first. Since it is live from the start, the first thing after
that playbook is a run for a commit known to pass (start `sandbox.yml` on main by hand, with a merged
pull request and its commit): a sandbox that fails a sound commit would close the agent's next change
and cost it a round.

### Standard changes, by the catalogue

`servicedesk/standard-changes.toml` is the catalogue of standard changes: what the owner approved
beforehand (decided 27 December 2026). `change-merge` reads it **from main**, through Forgejo, on every
pass, never from the pull request it is asked about. So a merge that changes the catalogue changes the
rules at once, and the catalogue is itself in its own `never` list: changing it waits for an approval.

**`never`** lists what is not a standard change whoever opened the pull request: the catalogue,
the workflows, `.claude/`, `infra/scripts/`, ruby, jennie and what faces outwards through them, the
router, and what reboots or acts by itself (patching, the runbook engine, the desk, the responder, the
sandbox). A pull request that carries `Change type: standard` and touches one of them is a normal
change: the change says which path, and the owner is asked. A file moved out of such a place is barred
by where it was. If the catalogue or the pull request's files cannot be read, no claim holds. Nothing
stops its author merging it all the same, as before; the change then ends in review and says
"although it changes …", so it shows.

**A `kind`** is a change the agent may carry through with nobody asked. All of this must hold, and
`change-merge` works it out from the diff – nothing the pull request says of itself counts:

1. every file it changes is one of the kind's paths, changed and not added, removed or renamed;
2. it is within the kind's limits (files and lines), and touches nothing in `never`;
3. its checks passed in the sandbox ("Checked before you are asked");
4. its pull request names one ticket, and **the owner raised that ticket**. A kind pre-authorises
   the owner's own requests: mail from anyone else still waits for an approval.

A kind is the agent's only with `agent = true` and only if every path is a data file (`.json`),
which the checks read and never run: after the sandbox, the commit runs the checks on talos with its
reach and nobody has read it. One kind today, `dashboard`: one dashboard file, a hundred
lines. It was ten until 28 December 2026, and never applied: the two requests there had been changed 28 lines
(ticket 44) and 56 (ticket 67), because moving a row is two lines for each panel it moves.

Then the change says which kind it is and why, and goes the way an approved one does: carried over,
checked on talos, merged, followed until it is shown applied, closed; the ticket is told at each
step, and solved when the change is closed. The kind stands for an approval of that diff: a diff that
changes afterwards spends it and the owner is asked, and a rebase of the same diff keeps it. The
action log's trigger names the kind where it would name the approval. **There was no shadow period**,
by the owner's decision: the first request for a dashboard change is its first use.

`change_merge_pre_authorised_total` counts them, `change_merge_standard_barred_total` the claims that
did not hold, and `change_merge_catalogue_agent_kinds` is -1 while the catalogue cannot be read.

### Advice from the agent

The agent had no seat where changes are approved: it wrote changes, and the owner read every other one alone. Now
**a pull request the agent did not write is read by it before the owner decides** (decided 27 December 2026;
`servicedesk_change_merge_advice`, `CHANGE_MERGE_ADVICE=on`):

1. When `change-merge` first sees the diff of a normal change, it hands the responder the pull request's title,
   description and diff (`POST /review`, `responder/CLAUDE.md`). The owner is not asked yet ("The owner is asked
   last" below).
2. The responder reads it read-only, capped at $0.50 and ten minutes, and answers a few lines and one verdict:
   `sound`, `concerns` or `cannot`.
3. `change-merge` writes that on the change as a followup that begins **"Advice from the agent – not an approval"**,
   names the commit it read, and ends with what the run cost. If no advice comes – the run failed, the responder
   stayed busy, the diff is over 96 KiB or binary, the day's limit is spent – the change says that once instead.

**The owner is asked last** (since 29 December 2026). On the first pull request that got advice, #178, the request
for approval was on the change a minute before the advice, so what the owner was handed was not yet complete. Now
`change-merge` holds its request until the advice is written, or until the change says that none comes, and asks in
that same pass. Advice takes a minute or two, but it waits behind whatever the responder is running, so the request
is held **half an hour at the longest**, counted from the first look at the diff, and a quarter of an hour for a
responder that is busy or away. After that the owner is asked without it, and an answer that still comes is counted
for its cost and not written. Only the moment waits: what is asked, of whom and in which words is the same after
`sound`, `concerns` or nothing. A diff that changes while the agent reads is read again first. One that changes
after the owner was asked gets its advice under the request, which stands and is not made twice. A change written
by hand is asked for by hand, so there the order is its author's.

**Last in GLPI's own order too.** On #181, change 57, the advice was written first and the request a moment later,
and GLPI still showed the request above it. GLPI orders a change's timeline by the second, and within one second by
each record's own number, which for a request (39) is far lower than a followup's (389). So before it asks,
`change-merge` lets the second turn: a second and a half after the last followup it wrote on that change, whether
that was the advice or what an approval will merge. `tests/test_change_merge.py` holds the wait.

**It is advice and nothing else.** No line of `change-merge` reads it to ask, to merge or to refuse: `sound` merges
nothing without the owner's approval, and `concerns` stops nothing they approved. What is kept of an answer is one
word out of a fixed set and a number, for counting; the text reaches GLPI escaped and cannot add a
`Pull request:` line to anything.

**Not its own work, and not a standard change.** A pull request from the agent's fork, and the one made of it when
it is carried over, get none: the agent would be reading itself. A standard change asks nobody and is merged in
minutes, so advice would arrive after it.

**What bounds it.** One run for a diff, at most three diffs of one change (a rebase is the same diff), and ten runs
a day (`CHANGE_MERGE_ADVICE_PER_DAY`). A responder that is busy or away is asked again after five and ten minutes
and then left, and half an hour after the first look at a diff none is waited for. The request runs beside the
pass, so a merge never waits for a run; advice that comes after its pull request was merged or closed says so.

**It is compared with how the diff ended**, from the records, like the agent's own changes ("The feedback loop"):

| How the diff it read ended | `sound` | `concerns` |
|---|---|---|
| Merged, and the merge shown applied | match | miss |
| Merged, and not shown applied | miss | match |
| The owner refused the approval, or the pull request was closed unmerged | miss | match |
| Replaced by another diff before it went in, with no refusal | no reference | match |

The last row is the weak one: nothing in the records says why a diff changed, so a concern is called borne out by
any change to it, and `sound` is left uncounted. So say `concerns` only for what should hold an approval up, which is
what the prompt asks. `cannot`, advice with no verdict and advice that came too late are not compared.

**The token.** `change-merge` now also holds the responder's token, in the same root-only file as Forgejo's. With it
a run can be asked of the responder, inside the responder's own caps; the desk has held it all along. Nothing flows
the other way: the responder cannot reach `change-merge`, and what it answers is data.

**First seen on #178**, on 28 December 2026: `sound`, 72% sure, for $0.03, on the change a minute after it was
asked for; the report is in `/var/lib/responder/reports/` (`Review_<number>…`). **Not yet seen**: `concerns`, and
a request for approval held for the advice.

### Closing on evidence

A merged change is closed by the program, on what the action log shows, and by the owner only when
the log cannot show it (decided 25 December 2026). `change-merge` reads the log in Loki each minute:

| What the log shows for the merge commit | The change |
|---|---|
| Nothing yet | Testing, for up to two hours |
| The runner's `apply:merge` succeeded, the checks' status on that commit is success, nothing left for a person | **Closed**, naming the run |
| The same, with something left for a person | Review, saying which playbook for which hosts; **closed** when the log shows each of those runs from a checkout that has the merge |
| The same, with something no playbook applies (the router, OpenTofu the runner refused) | Review, for the owner to close |
| A playbook or OpenTofu failed, the run failed afterwards, or no apply was seen in two hours | Review, saying why, and `change-merge-unapplied` in `grafana/` warns until a person has closed, refused or cancelled it |

`infra/scripts/apply.sh` writes the `apply:merge` entry around the whole merge: its detail says
what is left for a person, as `person: ci:lexie outside:jennie,ruby hand:router`, from one table in
that script (pattern, then playbook and hosts). A path the runner does not reach and no row names is
`hand`, so a gap in the table leaves a change in review and never closes one early. The person-run
playbooks (`ci`, `platform`, `ca`, `outside`, `fleet`, `offsite`, `sally`) end with
`infra/ansible/tasks/record-run.yml`, which writes `person-run:<playbook>` on each host that got
that far, with the checkout's commit; not in check mode, not for a run limited by tags, and marked
`uncommitted` from a checkout with changes of its own, which closes nothing.

What it takes an entry for: the runner's must have been shipped by talos, and a person's by the host
it names (the `host` label Alloy puts on the stream, which the writer of the line does not choose);
the commit must be the merge's own, or for a person's run one whose history has it, which Forgejo is
asked. **The log is evidence for closing a change and never for merging one**: whoever can write to a
host's journal can at most get a merged change closed early or left in review.

A change the owner closes, refuses or cancels meanwhile is followed no further. If Loki cannot be
read nothing is closed and merging goes on. Without `LOKI_URL` in its environment
(`servicedesk_change_merge_loki`) nothing is followed: a merged change is closed if it is standard
and put in review if not, as before.

### Tickets follow their changes

The desk asks GLPI every five minutes for the changes tied to each ticket someone raised that is
with the owner. While any is open nothing happens. Once none is and one is closed, the ticket is
solved, naming the change, and GLPI closes it a week later unless it is reopened. If every one was
refused or cancelled the ticket is told so once and stays the owner's, unless the last was the
agent's and refused with a reason ("Refused with a reason"). An alert ticket is not asked:
its change may be the fix, but only its resolve proves it (invariant 2).

### Invariants

1. **Only an approval asked of the owner counts**, or a kind of change they approved beforehand in the
   catalogue on main ("Standard changes, by the catalogue"), which `change-merge` works out from the diff
   and never takes from the pull request. Every approval on the change must be accepted,
   and at least one of them was asked of user `peet`. GLPI lets only the person asked answer an
   approval (`CommonITILValidation::canAnswer`), forces a new one to `waiting`, and never lets its
   target be changed. An approval asked of a group, or of any other account, merges nothing, and
   neither does a change whose `global_validation` says accepted with no such approval behind it.
   The `service-desk` account, whose login this shares, may ask for an approval (the least right that
   lets the API show them) and cannot answer one.
2. **The pull request must name the change.** The desk's account can edit a change, so a change
   pointing at a pull request proves nothing by itself. The line in the pull request can only be
   written by someone who can already write to the repository. `change-merge` writes it only for a
   change it has just opened itself, never for one it found in GLPI; the pull request it makes
   when it carries one over names that same change.
3. **An approval covers a diff.** What is remembered is the files and the lines added and removed.
   If that changes after the approval, the approval is spent and a new one is needed; a rebase onto
   `main` does not change it. A diff with binary files, or over 5 MB, is tied to its commit instead.
   The merge names the commit (`head_commit_id`), so a push in the same second is refused by Forgejo.
   An approval already given when a new diff is first seen was given for another one, and is spent
   too: that closes the minute between a push and the next look. For a pull request from a fork
   it holds from the first look, so only an approval given after the change said what it covers counts.
4. **One repository, and no fork is merged as it is.** `servicedesk_change_merge_repos` lists
   `peet/homelab`. A pull request from a fork is never merged: the checks never ran on it with
   talos's reach (`responder/CLAUDE.md` invariant 9), and a pass in the sandbox is no substitute. One from a fork on the list is carried over on approval
   (above), and what is merged is the pull request made here, once its checks have passed.
   A draft, a closed one and one not into `main` are refused too.
5. **The action log first.** `merge:pull-request`, with the change as the trigger and the commit, is
   written before the merge and again after. If it cannot be written, nothing is merged.
6. **The token is the risk.** `change-bot` needs write access to merge, and Forgejo has no narrower
   right, so the token could also push a branch, which CI on talos would run. It is in
   `/etc/change-merge/change-merge.env`, root-only, on a host only a person deploys to, and in
   Bitwarden's restricted project. It also means **GLPI is now a way into `main`**: whoever is `peet`
   in GLPI, or root on glpi, can merge a pull request that names a change and has passed its checks.
   Where carrying over is live, the token does push a branch, on purpose: the commit the owner
   approved. So an approval in GLPI then also decides **what talos runs**, before anything is merged.
   The sandbox does not change that: there the token starts a workflow that is main's own, and the
   unapproved commit runs only where it can reach nothing.
7. **One change for a pull request, and its text is untrusted.** The change it opened is saved before
   anything else is tried, so a description Forgejo will not take is retried with the same change
   and never answered with a second. The title, author and branch are escaped, and cannot add a
   second `Pull request:` line to the change. `Change type: standard` decides only whether the owner
   is asked and where the change ends; it merges nothing, and it holds only for a diff that touches
   nothing in the catalogue's `never`.
8. **The agent's advice decides nothing.** What the responder answers about a pull request is written on the
   change and counted; whether the owner is asked, what is merged and what is refused are worked out without it
   ("Advice from the agent"). All that waits for it is the moment the owner is asked, half an hour at the longest,
   and that wait ends the same way whatever it says. `tests/test_change_merge.py`'s `Advice` holds that a verdict of
   `sound` merges nothing and one of `concerns` stops nothing.

### Setting it up

A person does this once, since it makes an account that can write to the repository:

1. On forgejo, make `change-bot` and its token (scopes `write:repository` and `write:issue`, the
   second for the comment on the pull request):
   `runuser -u git -- forgejo admin user create --config /etc/forgejo/app.ini --username change-bot --email change-bot@noreply.home --random-password --must-change-password=false`
   (without the last flag Forgejo refuses the account's token until its password is changed; the `forgejo`
   role clears it as well),
   then `... forgejo admin user generate-access-token --config /etc/forgejo/app.ini --username change-bot --token-name lexie --scopes write:repository,write:issue`.
2. In `peet/homelab`, Settings, Collaborators: add `change-bot` with Write. If `main`'s protection
   has a merge whitelist, add it there too.
3. Put the token in `homelab-private/servicedesk/secrets.env` as `CHANGE_MERGE_TOKEN` and run
   `infra/scripts/vault.py import servicedesk/CHANGE_MERGE_TOKEN`, before the change that adds its
   manifest line is merged.
4. `ci.yml --limit lexie`. The `glpi` role, applied on merge, gives the desk's profile the right to
   see approvals.

### Switching it off

Stop `change-merge` on lexie, or set `servicedesk_change_merge_mode: shadow` and run `ci.yml`: it
then says on each change what it would merge, opens no change, and merges and rebases nothing. Revoking
`change-bot`'s token in Forgejo stops it at once from anywhere. To stop only the agent's advice, empty
`servicedesk_change_merge_advice` and run `ci.yml`.

### Metrics

`/var/lib/change-merge-metrics/change-merge.prom`, linked into node-exporter's textfile directory:
`change_merge_merged_total`, `change_merge_refused_total`, `change_merge_approved_waiting`,
`change_merge_oldest_approved_seconds`, `change_merge_changes_opened_total`,
`change_merge_plans_unwritten_total`, `change_merge_pulls_without_change`, `change_merge_live`,
`change_merge_closed_total`, `change_merge_unapplied_total`, `change_merge_promoted_total`,
`change_merge_dropped_total` and `change_merge_turned_down_total`, the agent's advice as
`change_merge_advice_total{verdict}`, `change_merge_advice_scored_total{result}`, `change_merge_advice_cost_usd_total`,
`change_merge_advice_cost_month_usd` and `change_merge_advice_confidence_scored_sum` and `_count`, the gauges `change_merge_awaiting_approval` and
`change_merge_oldest_awaiting_seconds` (changes that have asked the owner and have no answer), `change_merge_applying`, `change_merge_waiting_for_person`,
`change_merge_unapplied` and `change_merge_promotes`, and when GLPI and Forgejo were last
both read. `change-merge-stuck` in `grafana/` warns when an approved change has waited two hours or neither
has been read for fifteen minutes, `change-merge-unrecorded` when a pull request has been open for
fifteen minutes with no open change, and `change-merge-unapplied` while a merged change is not shown
applied.

## The plans of a change

A change in GLPI has fields of its own for what is not its description: Impacts, and the Deployment
plan, Backup plan and Checklist. A change keeps its reason in the description and the rest there, by
the owner's decision of 24 December 2026, whoever opens it.

GLPI's high-level API, which everything else here uses, has no property for those fields. Its classic
API does, so the desk and `change-merge` use that for this one write and nothing else: a session as
`service-desk`, one update of the change, and the session ended. The desk uses it for one thing
more, which the high-level API has no route for either: tying a planned change to its ticket. `classic_url` and
`classic_app_token` in `glpi.json` say where and with which app token; GLPI admits the classic API
from lexie alone (`glpi/CLAUDE.md`, invariant 3). Without those two keys neither program calls it.

The plans are for people, so nothing waits for them. The desk makes its change with the whole plan in
the description and then moves it in one write; if that fails the description still has it, and
`service_desk_change_plans_unwritten_total` counts it. `change-merge` leaves its description alone
(the program reads its first line back), tries again each minute while the change is open, and counts
a change once in `change_merge_plans_unwritten_total`. Both say why in their journal. No alert: a
refusal costs a tidy record, not a window or a merge.

## What it is held to

The measures are named before the desk is judged by them, and each has a target the owner sets
(decided 27 December 2026). They are `servicedesk_kpi_targets` in the role's vars: a number is a target,
published as `service_desk_kpi_target{kpi}`; `null` is a target still to be found, which is measured
all the same and has no target shown. Setting one is a pull request of the owner's.

| Measure | What it is | Where it comes from |
|---|---|---|
| `match_rate` | How often what a line recommended is how the ticket really ended | `service_desk_recommendations_total{result="match"}` over those scored `match`, `partial` or `miss` ("The feedback loop") |
| `confidence_gap` | How far the models' stated confidence runs ahead of that | `service_desk_confidence_scored_sum` over `_count`, by line, less the match rate |
| `resolve_hours` | Mean time from a ticket's start to its solution | `service_desk_solved_seconds_total` over `service_desk_solved_tickets_total` |
| `solved_without_owner` | Share of tickets solved below line 3 | `service_desk_tickets_solved_total` |
| `first_time_approval` | Share of the agent's changes approved as it wrote them | `change_merge_promoted_total` against `change_merge_turned_down_total` |
| `cost_per_ticket_usd` | What the models cost on one solved ticket | `service_desk_solved_cost_usd_total` over `service_desk_solved_tickets_total` |
| `cost_month_usd` | What the models cost in a calendar month | `service_desk_ai_cost_month_usd`, and `change_merge_advice_cost_month_usd` for the agent's advice on pull requests |

**Cost is kept by ticket.** Every model call the desk makes or asks for is a row in its `spend` table:
the ticket, the line and what the call reported it cost (line 1 from the tokens used, the responder from
what `claude` reported). A ticket's total goes into its solution when it is a cent or more ("The models
cost $0.31 on this ticket."), and into the measures when it is solved. Claude Code sessions with the
owner are not counted: the desk cannot see them.

**Who raised the ticket is part of each measure**: `origin="person"` or `origin="alert"`. An alert that
clears by itself in two minutes and a request that waits a day for an approval are different things,
and one figure over both says nothing about either. A ticket from the desk's own checks
(`synthetic="true"`) is left out.

**What each line said is kept, with how sure it said it was.** Line 1's answer carries a `confidence`
from 0 to 100, and the responder's reports a `CONFIDENCE:` line beside their verdict. The `said` table
holds the ticket, the line, the words and the number, for comparing with how the ticket ended.

### The feedback loop

Once a ticket has stayed solved, each thing a line said on it is compared with how it ended, and the result
is a row in `scores` (`DESK_FEEDBACK_MODE=on`, `servicedesk_feedback_mode`; decided 27 December 2026). It
waits a day for an alert's ticket, because an alert that comes back within a day reopens it, and a week for a
ticket a person raised, because they may reopen it. It writes to the desk's own database, and what the owner's
words showed a line lacked goes from there to the agent's notes ("The agent's own view") and nowhere else.

| Line | How it is scored |
|---|---|
| 1 | From the records. A runbook it chose: `match` if the ticket was solved at line 1 by that run, else `miss`. Leaving it alone: `match` if the alert cleared. Handing it on: `match` if a later line or a person then had to act, and no reference if it cleared by itself. A runbook a rule ran is no recommendation, so there is nothing to score. |
| 2 | `match` from the records when the runbook it named ended the ticket, or when it said nothing needed doing and the alert cleared with nobody writing a word. Otherwise against **what the owner wrote**, by line 1's model with a fixed set of answers: `match`, `partial`, `miss` or no reference, one sentence on what the owner knew that the finding lacked, and the kind of thing that was missing. |
| The agent | From the records. A change that was approved, carried out and left solved: `match`. One the owner refused: `miss`, with their reason, at once, unless the refusal took the request back ("Refused with a reason"): that is left out. One on a ticket the owner reopened: `miss`. A question is counted as `asked`, beside the rate and not in it. |
| The agent's advice | From the records, by `change-merge` and in its own counters, since a pull request of the owner's has no ticket: `sound` against a merge shown applied, `concerns` against anything else ("Advice from the agent"). The dashboard and the weekly report show it beside the lines. |

- **The reference is the owner's own words**: their solution, and on an alert's ticket their followups. On a
  ticket a person raised the followups are the request itself, and a sender's words are never a reference,
  so mail cannot write its own score.
- **No reference is a result, and it is counted**: the alert cleared and nobody wrote what they did, or the
  note said too little ("done"). A high count is a finding about the closing notes, not about the line.
  So the hand-over to line 3 now ends by asking the owner to write what they did and why.
- **What was missing is one of** documentation, method, architecture, data, ownership, access or the agent
  itself, in `service_desk_gaps_total{gap}`. Three tickets on one application with the same one are a problem
  ("A gap is a problem too").
- **Bounded**: a comparison that needs the model is one small call, counted as `line="feedback"`, at most
  twenty a day (`DESK_FEEDBACK_PER_DAY`); the rest wait. GLPI or the model being away delays a ticket by
  fifteen minutes; an answer that is none leaves the line without a reference.
- **Not judged**: whether a question the agent asked could have been answered from the records. That is
  counted as `asked` and left for a person to read.

## The agent's own view

The lines kept nothing of what a ticket taught them: the feedback loop wrote down what the owner knew that a
line did not have, and the next run on that application started as bare as the last. Since 29 December 2026
**that sentence becomes a note the next run is given** (decided 27 December 2026; `servicedesk_view_repo`,
`DESK_VIEW_REPO`).

- **Where it is.** `peet/homelab-agent` on Forgejo: private, mirrored nowhere, and no part of this
  repository, which is public. `applications/<key>.md` is the page of one application, by its key in
  `glpi/services.json`, and `general.md` is for tickets that name none, as one a person raised does. A
  finding of the weekly report is filed under the report, which is not what it is about: where it names a
  host that one application has to itself, the note goes on that application's page and that page is the one
  sent. The desk keeps a copy in
  `/var/lib/service-desk/view` that it may lose: Forgejo's is the one that counts.
- **What the desk writes.** One line at the end of a page for each time the owner's words showed a line
  falling short: a result of `partial` or `miss` that line 1's model judged against what the owner wrote,
  and a change of the agent's the owner refused with a reason. The line is the date, the ticket, which
  line, the kind of gap and the sentence the score holds: `- 2026-12-28, ticket 51, line 2 (agent): …`.
  A match teaches nothing and is no note; neither is what only the records say (a reopened ticket, checks
  that failed), nor a refusal that took the request back.
- **What is yours.** Everything else on a page. Write what the agent should know, correct a note, delete
  one: the desk takes the pages as Forgejo has them every ten minutes, before it adds anything, and changes
  no line but its own. It keeps its newest forty notes on a page and moves older ones to `archive/`, by
  their form (`- <date>, ticket <n>, `): a note you want kept for good, reword so that it no longer
  begins that way.
- **Who reads it.** Line 2, the planning agent and the agent that carries requests out: the desk sends the
  page of the ticket's application and the general one with the task (`view` in what it sends,
  `responder/CLAUDE.md`), each cut in the middle beyond 8,000 characters. **A page reaches only runs on
  its own application.** Line 1 is not sent it, and neither is the agent's advice on a pull request, which
  has no ticket. The responder holds no key to the repository and cannot read it for itself.
- **The week's additions** are in the weekly report, by page, with where to read them
  (`estate-report/CLAUDE.md`).

**What it rests on.** A note is a model's sentence about the owner's words, or the owner's own, and a later
run will read it, so it is the one place where something written on a ticket could reach a run on another
ticket. So: only the owner's words are ever the reference (a sender's never are, "The feedback loop"); a note
is one line of 300 characters with `<>[]` taken out, so it starts no heading, link or second note; a run gets
it fenced as data with the ticket, and the page every line follows says a note grants nothing and is checked
before it is rested on (`responder/root/etc/responder/working.md`, 3); and the owner sees each week what
was added. Whoever can write to that repository can tell the agent things, which is the owner and the two
accounts they gave write access. A link in the repository is checked out as a file and never followed, so a
page cannot be pointed at a file on lexie.

**The key.** The desk reaches the repository over SSH with a deploy key the `servicedesk` role makes on
lexie: `/etc/service-desk/view-key`, root-only, handed to the desk by systemd like GLPI's login. It never
leaves lexie, so Bitwarden holds nothing for it, and a rebuilt lexie gets a new one. It opens that one
repository and no host. Forgejo's host key is the one pinned in `infra/ansible/known_hosts`. **The owner
adds the public half to the repository once**, with write access (Settings, Deploy keys): `ci.yml` prints
it, and what to do with it, for as long as the repository does not take the key. Until then, and whenever
Forgejo is away, the notes wait in the desk's database and the pages last taken are the ones sent; the
journal says so once, and `service_desk_view_waiting` counts them. No alert: nothing is lost by the wait.

**Not yet seen live**: the first look after `ci.yml` and the key. It should write the two notes ticket 51
left, the weekly report's finding on prometheus's disk, on `applications/prometheus.md`.

## Metrics

`/var/lib/service-desk-metrics/service-desk.prom`, linked into node-exporter's textfile
directory: tickets opened, folded into their cause, open by line, solved by line and outcome, requests withdrawn by the owner, escalations by reason,
AI cost by line (the planning agent's as `line="plan"`), `service_desk_plans_total{outcome}`
(plan, questions, cannot, failed, unfiled, limit, off, and change, shadow, unproposed, unopened and line2
where it carries requests out), `service_desk_l1_consecutive_failures`,
the spool size, the last GLPI success and the file's own timestamp. Patch windows add `service_desk_changes_total{outcome}`
(succeeded, failed, unverified, expired, cancelled), `service_desk_change_windows_open` and
`service_desk_change_plans_unwritten_total`; `service_desk_runbook_changes_total{outcome}` counts the
changes recorded for runbooks, `service_desk_problems_total{outcome}` the recurring alerts (opened, joined,
closed, or shadow) and the gaps made a problem (gap-opened, gap-joined, gap-shadow), and `service_desk_approvals_total{outcome}` the runbooks proposed for approval
(asked, and how each ended), with `service_desk_approvals_waiting` and `service_desk_approvals_oldest_seconds` for those not
yet answered. `service_desk_solve_seconds_sum{line}` and `_count{line}` give the time from a ticket's start to its
solution by the line that solved it, a ticket solved by hand in GLPI counting as line 3.
`service_desk_solved_tickets_total`, `service_desk_solved_seconds_total` and `service_desk_solved_cost_usd_total`,
each by `origin` and `line`, are the same tickets with who raised them and what the models cost on them;
`service_desk_ai_cost_month_usd` is the month so far, `service_desk_confidence_sum{line}` and `_count{line}` what
the lines said of their own recommendations, and `service_desk_kpi_target{kpi}` the targets set ("What it is held to").
`service_desk_recommendations_total{line,origin,result}`, `service_desk_confidence_scored_sum{line}` and `_count{line}`
and `service_desk_gaps_total{gap}` are the feedback loop's; `service_desk_view_entries_total{page}`,
`service_desk_view_waiting` and `service_desk_view_last_read_timestamp_seconds` the agent's view's. The `homelab-servicedesk`
dashboard shows these beside `change-merge`'s, and the weekly report has them as a section of its own
(`estate-report/CLAUDE.md`). `grafana/` alerts on the desk not working (critical)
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
`DESK_INVESTIGATIONS_PER_DAY=0` there (unset, which is how it ships, there is no limit), and to
stop only the planning agent set `DESK_PLANS_PER_DAY=0`, which stops it carrying requests out as
well; to have it plan and no more, empty `DESK_IMPLEMENT_MODE`; to have no problem opened or noted,
empty `DESK_PROBLEMS_MODE`; and to have nothing written to the agent's view or sent from it, empty
`DESK_VIEW_REPO` (`servicedesk_view_repo`). Each needs `ci.yml` or an edit and a restart by a person.

## Testing

`python3 -m unittest discover -s servicedesk/tests` (in CI): the grouping rules (one ticket
for each alert, dependants joining and folding in), the settle,
reopening, every path through the lines, a ticket that waits on a third party, enum casing, a refusal and a 429, no daily limit unless one is set, proof
of resolve, injection, HTML escaping, GLPI down then up, a restart in mid-ticket, hand-opened
tickets and the owner's reassignments, against local servers standing in for GLPI, the engine,
the responder, Anthropic and Home Assistant, with a clock the tests move.
`test_desk.py`'s `Planning` covers the planning agent: a plan filed as a change with its fields
and its tie to the ticket, questions, a second run that reads the answer and rewrites the change,
a failed run and its cost, the responder away, every refusal by GLPI, the daily limit, a removal
GLPI refuses, a restart, and text that tries to pass as markup or as a pull request line.
`Implementing` and `ImplementingInShadow` cover a request carried out: one that finds the agent by
itself, an incident that does not, the change handed on or only shown, one that could not be
handed on, questions answered and the three runs the desk starts, the owner's own assignment, what
the agent cannot make a change of going to line 2 once and from there to an approval, a
change refused with a reason going back to the agent, one refused with none or after three runs
staying the owner's, a refusal that takes the request back ending it with no further run, one the model
cannot read yet or gives no answer on, and the ticket solved when the pull request's change is closed.
`Problems`, `ProblemsInShadow` and `NoProblems` cover an alert that keeps coming back: the third solve
opening a problem with its ties and the ticket for the agent, nothing before it, nothing written on a
solved ticket, a later solve joining, another host or unit, the thirty days, what was solved before the
desk counted, a synthetic alert, GLPI refusing the problem or a tie, GLPI away, no agent, a problem the
owner closed, escaping, the problem solved after thirty quiet days and not before, the metric, what
shadow writes and how often, and nothing at all unless the mode says so.
`Gaps`, `GapsInShadow` and `NoGaps` cover a gap the lines keep falling into: the third ticket opening a problem
with its ties and no ticket for the agent, another gap or application, a ticket counted once, a match or a miss
with no gap named, a later ticket joining, a problem the owner closed, the thirty days, escaping, GLPI refusing
or away, a ticket that names no application, what shadow writes and how often, shadow's count once the mode is
live, and nothing unless the mode says so.
`WhatATicketRefersTo` covers the records the agent is shown: a number as a ticket and as a change, a
pull request by the change that lists it, the owner's answer followed and nobody else's words, a number
GLPI does not have, GLPI refusing, the cut, line 2 and the planning agent, and an alert naming nothing.
`PullRequestThatNeverCame` covers the ticket being told, once, when no change names it a quarter of an
hour after the agent's was handed on, and not when one came, when GLPI could not say, or when nothing
was handed on.
`WhatLine2Names` covers a runbook in a finding: run for a ticket from the weekly report, said in the
hand-over for what it is when it ran, failed, was not on offer or waits for an approval, nothing said when
none was named, and a name that is none never repeated. `WhatTheOwnerWrote` covers the owner's followups
going to line 2 when it looks again, nobody else's, the last few and each cut, and GLPI refusing the timeline.
`AgentsView` covers the agent's own view, against a bare repository beside the desk's database: a note on the
application's page or the general one, none for a match or for what only the records say, a refusal's reason,
the repository away and back, nothing put twice, the owner's edits kept and sent, another application's page
not sent, a finding of the weekly report filed under the application it is about, the archive, a long page cut, a link never followed, markup taken out, what was scored before, and
nothing without a repository.
`Approvals` covers a runbook that waits for the owner, and one a person asked for that an alert would run
unasked (offered, asked of the owner, run on their own approval alone, refused): the change and the request, nothing run
before the answer, one run on approval, a refusal, a failed or refused run, the engine or GLPI away,
a ticket solved meanwhile, a week unanswered, a ticket a person raised, and a reboot: its alerts
paused for the run and a little after, nothing left paused when it failed or the engine was away,
Grafana refusing the pause, and a restart pausing nothing.
`RunbookChanges` covers a runbook's change: closed or in review by its outcome, its plan fields and
its tie to the ticket, one for each target, none for a run that did nothing, GLPI refusing it and
GLPI down.
`test_change_merge.py` covers merging on approval, against local servers standing in for GLPI and
Forgejo: whose approval counts, the pull request naming the change, a diff that changes before and
after the approval, a rebase, a branch behind main, failed and pending checks, a refused merge, the
action log, shadow mode, a restart, and an outage of either side. And every pull request having a
change: one opened and the owner asked, once however often it is looked at; a standard change asking
nobody; the change following a pull request merged or closed in Forgejo; one merged before it was
recorded; a description Forgejo refuses, a change GLPI refuses, and text that tries to list a second
pull request. And the plans: each kind's wording, written once, tried again and counted once when
GLPI refuses, a wrong app token, no classic API, and a change written by hand left alone; the plan a
description carries, and one edited later. The tickets a pull request names: tied and told once, by
number or address, closed or missing ones, a refused tie, a cancelled change. And closing on
evidence, against a local server standing in for Loki: each row of its table, an entry from another
host or for another commit, a merge that got another commit, a run that proves nothing, Loki away, a
restart, and text in the log that tries to pass as what is left. And carrying over (`Carrying`,
`CarryingInShadow`): the owner asked in its own words, nothing pushed before the approval, the
approved commit carried over and merged on its checks, a push that spends the approval, failed
checks, a refusal with and without a reason, the diffs and forks never carried over, a refusal by Forgejo, a run that stopped halfway,
and shadow mode. And the agent's advice (`Advice`): asked once for a diff and written on the change in its
own words, the owner asked after it and not while the agent reads, asked without it when none comes or half an
hour has passed, nothing merged on `sound` and nothing stopped by `concerns`, each row of its table, a rebase, the three
diffs and the day's limit, the agent's own pull request and a standard change left out, a busy responder, a failed
run, a diff too large, advice with no verdict or a word that is none, advice that comes after the merge or not at
all, a restart, GLPI refusing the followup, escaping, and nothing unless it is switched on. `test_desk.py`'s
`FollowsItsChanges` covers the desk's side: solved on a closed change, waiting while one is open,
given back when all were dropped, and an alert ticket left to its resolve.
`test_changes.py` covers the patch windows: each host's own token and DESK_TOKEN refused, both 409s,
429, every 503 with its clean-up, success, failure, a verification that never recovers, expiry, a late
close, a restart mid-window, a repeated close, escaping, and every silence excluding the heartbeat;
and the plan moving to GLPI's own fields, or staying in the description when GLPI refuses it.
`scripts/verify.sh` runs synthetic alerts against the live desk and, last, opens and closes a patch
window for navidrome; `--full` adds one alert that spends money, because it reaches the models.

`tests/real_glpi.py` also opens, notes, closes and reviews a change in GLPI, which needs
`change_category` in `glpi.json`, and says so if it is missing. It walks the real `Desk` through a real GLPI 11.0.13 built by the `glpi` role in a
container (its header says how); it is run by hand, never in CI, and Anthropic is not called.
What it found is in `FakeGlpi`: the timeline lists `{"type", "item": {..., "user": {"id", "name"}}}`
(so "has the owner written" is decided by the author's name, not by counting), adding a team member
twice is a 400, a token GLPI no longer accepts is a 400 `Invalid OAuth token`, and a wrong
password is a 400 `invalid_grant`.
