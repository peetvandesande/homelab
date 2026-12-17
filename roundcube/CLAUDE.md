# Roundcube

Webmail at `https://mail.peetvandesande.com/`, on ruby, for the mailboxes ruby
holds. Roundcube and its MariaDB run in Docker in `/opt/roundcube`. The stack is a
repository of its own, `peet/roundcube` on Forgejo; the playbook fetches its `main`
branch itself, so no clone is needed. What surrounds it on ruby is here.

| Part | Where |
|---|---|
| Compose file, Roundcube's settings, `update.sh` | `peet/roundcube` |
| nginx site and rate limits, fail2ban jails, update timer | `ruby/` |
| The container's submission port on dummy0 | `wireguard/ruby/services/etc/postfix/master.cf` |
| What installs all of it | `infra/ansible/roles/outside_host/tasks/roundcube.yml` |

It replaced a hand-unpacked install on 14 December 2026, since removed; its last
database is in `/opt/roundcube/backups/old-install.sql.gz`. Postfix,
Dovecot and PostfixAdmin use ruby's own MariaDB, not this one.

## Deploying

Run by a person, as everything on ruby is. The playbook fetches the stack
repository's `main` from Forgejo itself, so a change deploys only once it is pushed to
that `main`.

```sh
git -C ~/projects/homelab pull
cd ~/projects/homelab/infra/ansible
ansible-playbook -i inventory/outside.yml outside.yml --ask-become-pass --limit ruby --tags roundcube
```

`--tags roundcube` runs this part alone, with Postfix's services and the jails it needs. Leave it off to converge all of ruby.

## Updating

`/opt/roundcube/update.sh` updates within the series the compose file names: dump,
pull, restart if an image changed, and back to the previous images if the new
ones are not healthy. `roundcube-update.timer` runs it on Sundays at 05:30 Paris
time; `outside_host_roundcube_update` in the role's vars turns that off. Runs are
in the action log, `{identifier="homelab-action"} |= "roundcube-update"`; a failed
one leaves the unit failed, which alerts.

## Invariants

1. **The stack's subnet is 172.16.200.0/24, and it has one network.** The subnet
   is named in `fail2ban/jail.d/roundcube.conf` and in the stack's
   `remoteip.conf`, and has to stay inside 172.16.0.0/16, which is what ruby's
   firewall opens to the mail ports. ruby's `docker-dns-sync` gives a
   container with two addresses no name.
2. **Never drop that subnet from fail2ban's `ignoreip`.** Dovecot and Postfix see
   every webmail login as coming from the container, so one person's typos would
   ban everybody. The `roundcube-auth` jail bans the real client, from
   Roundcube's own log lines.
3. **Roundcube logs to the journal as `roundcube`**, through `/dev/log`, not to
   `docker logs`. Both fail2ban and Loki read it there.
4. **Accounts belong to a mail host.** Roundcube's `users.mail_host` is
   `mail.peetvandesande.com`. Change the IMAP host name in the compose file
   without changing those rows and everyone gets an empty account.
5. **Postfix binds dummy0 for the container**, so it waits for dummy0 at boot
   (`postfix.service.d/local-deps.conf`). `rc-cleanup` on that port strips the
   headers that would show the container and the client.
6. **The site is open to the VPN and the home LAN only.** The vhost says why, and
   that it is temporary. The container has PHP of its own, so what Debian has
   patched says nothing about it: check the image before opening the site.

## Monitoring

The `kind: service` blackbox probe loads the login page every minute over the
tunnel (`lab-service-unhealthy`), and `systemd-unit-failed` covers the update.
