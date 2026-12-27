# talos

CT 111, `talos.home`. The deploy runner for this repository: a Forgejo Actions
runner in host mode, label `talos`, registered for `peet/homelab` only. Separate
from lexie's runner because everything an account holds is available to every
workflow it runs, and lexie's runs the job search repositories too.

Today it runs the checks and publishes to GitHub. It gets deploy credentials at
task 13 in `infra/README.md`, and not before.

`.forgejo/workflows/checks.yml` drives it; `infra/scripts/ci-checks.sh` holds the
checks, so a person can run them without the runner.

`.forgejo/workflows/sandbox.yml` is its second workflow: the same checks on a commit nobody has
reviewed, where the commit can reach nothing (invariant 5). `change-merge` on lexie starts it.

## Rebuilding

1. Reservation, `pct create`, then `ca/scripts/enrol.sh 192.168.8.59 talos`.
2. `ansible-playbook ci.yml --limit talos` from `infra/ansible`, then `fleet.yml`
   limited to it.
3. A rebuilt `talos` has new keys. A person adds the new
   `/var/lib/forgejo-runner/.ssh/github.pub` to the GitHub repository as a deploy key
   with write access and removes the old one, copies `.ssh/pistis-mint.pub` over
   `talos/pistis-mint.pub`, and runs `ansible-playbook ca.yml`.
4. `scripts/verify.sh`.

## Invariants

1. **Publishing to GitHub happens only after the checks pass on `main`.** The
   publish step comes last in the job, so a failed scan stops it. Forgejo's
   built-in push mirror must not be used: it pushes without waiting for checks,
   and GitHub is public.

2. **Registered for one repository.** A wider scope would let any other
   repository's workflow use the GitHub key.

3. **The only write access here is the GitHub key, OpenTofu's state and minting
   tokens for new hosts or re-issuing the reachable ones with approved names.**
   `verify.sh` asserts those two keys are the only ones.
   The keys never leave this host, and the runner's own secret is made here too,
   so none is in Bitwarden: a rebuild makes new ones. The minting key is forced to
   `homelab-mint-token --restricted` on pistis (`ca/CLAUDE.md`). `/etc/forgejo-runner/tofu.env` holds the state
   database password and passphrase and a Proxmox token that can only read.

4. **Never force-push to GitHub.** If GitHub has commits Forgejo lacks, the
   publish step fails and a person reconciles it. ruby and jennie pull from
   GitHub.

5. **A commit nobody has reviewed runs only in the sandbox.** Everything in invariant 3 is
   available to whatever a job runs, so the agent's changes used to wait for the owner's approval
   before talos ran them at all. `sandbox.yml` checks one before that, and keeps it away from all
   of it:
   - **The workflow is main's.** It is started by a dispatch that names `main`, with the pull
     request and the commit as inputs, which are checked to be a number and a commit id before
     anything uses them. The commit under review never supplies a workflow.
   - **The commit is fetched from this repository**, from `refs/pull/N/head`, into a clone with no
     hooks, and the job stops if it is not the commit that was asked for. Nothing is fetched from
     the fork.
   - **`/usr/local/bin/homelab-sandbox-checks` runs the checks under bubblewrap**: every namespace
     unshared, so no network; an empty environment, so no token; `/usr` and `/opt/ci` read-only;
     none of `/etc/forgejo-runner`, `/var/lib/forgejo-runner` or the keys in it; twenty-five
     minutes at most. The one writable place is the run's own clone, removed afterwards.
   - **OpenTofu's providers are copied beforehand**, outside the sandbox and from main's files
     (`tofu providers mirror`), since `tofu init` cannot download them in there.
   - **What comes out is a status**, `sandbox / checks`, with the names of the failed checks cut
     down to plain words: they are printed by a file of the commit under review.

   It needs unprivileged user namespaces in the container, which CT 111 has (nesting). The sandbox
   is a second fence, not the reason the agent's code may run: a kernel fault could let a process out
   of it, and what it would find then is this account. The approval is still what lets talos run a
   commit with its reach.
