# PostfixAdmin

Where ruby's mail domains, mailboxes and aliases are managed, at
`https://ruby.peetvandesande.com/postfixadmin/`, from the home LAN and the VPN. It
runs in Docker in `/opt/postfixadmin`. The stack is a repository of its own,
`peet/postfixadmin` on Forgejo; the playbook fetches its `main` branch itself, so no
clone is needed. What surrounds it on ruby is here.

| Part | Where |
|---|---|
| Compose file, settings, `update.sh`, `schema.sh` | `peet/postfixadmin` |
| nginx site with all of ruby's admin pages, update timer | `ruby/` |
| What installs all of it | `infra/ansible/roles/outside_host/tasks/postfixadmin.yml` |

The old install, 3.3.13 in `/var/www/postfixadmin` with its php-fpm pool, stays as
the way back until it is removed: it works on the upgraded tables, so going back
is putting the previous nginx site in place.

## Deploying

Run by a person, as everything on ruby is. The playbook fetches the stack
repository's `main` from Forgejo itself, so a change deploys only once it is pushed to
that `main`.

```sh
git -C ~/projects/homelab pull
cd ~/projects/homelab/infra/ansible
ansible-playbook -i inventory/outside.yml outside.yml --ask-become-pass --limit ruby --tags postfixadmin
```

`--tags postfixadmin` runs this part alone. Leave it off to converge all of ruby.

## Updating

`/opt/postfixadmin/update.sh` updates within the series the compose file names:
dump, pull, restart if the image changed, and back to the previous image if the
new one is not healthy. `postfixadmin-update.timer` runs it on Sundays at 05:45
Paris time when `outside_host_postfixadmin_update` is true. Runs are in the action
log, `{identifier="homelab-action"} |= "postfixadmin-update"`; a failed one leaves
the unit failed, which alerts.

A release that changes the tables fails that way on purpose. Read its release
notes, then run `sudo /opt/postfixadmin/update.sh --schema`.

## Invariants

1. **The database stays on ruby, not in a container.** It is the `postfix`
   database in ruby's MariaDB. Postfix (account `postfix`) and Dovecot (account
   `dovecot`) read it for every message and login, so mail must not wait for
   Docker or stop for an update.
2. **PostfixAdmin's account, `postfixadmin_web`, cannot change tables.** Only
   `schema.sh` does, with an account it makes and drops, after a dump.
3. **`encrypt` is `ARGON2ID`**, Dovecot's `default_password_scheme`. Another scheme
   can lock people out of their mail.
4. **The stack's subnet is 172.16.201.0/24, and it has one network.** Its gateway
   is named in the stack's `apache/proxy.conf`, and it has to stay inside
   172.16.0.0/16, which ruby's firewall and Postfix's `mynetworks` accept welcome
   messages from.
5. **PHP stays on ruby** whatever happens to php-fpm: `/usr/local/bin/backup` is a
   PHP program.

## Monitoring

The `kind: service` blackbox probe loads the login form every minute over the
tunnel (`lab-service-unhealthy`), which needs the database to answer, and
`systemd-unit-failed` covers the update.
