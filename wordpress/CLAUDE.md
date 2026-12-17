# wordpress

sogode.com's WordPress on ruby: a container on `localhost:19080` behind ruby's
nginx. The vhost file also carries social.sogode.com, a static site whose
root is `/var/www/social.sogode.com`, and short links on sogode.com that
redirect to YouTube, Outlook bookings and documents under social's `/docs/`.

```
ruby/etc/nginx/sites-available/sogode.com   the vhost, as live on ruby
scripts/install-ruby.sh                     sudo ~/homelab/wordpress/scripts/install-ruby.sh
```

The file was taken from ruby on 30 October 2026. Since then: the login
restriction; social.sogode.com on IPv6, which its AAAA already promised; the
HTTP redirect keeps the path; uploads up to 500M; the short links restored
from the 3 August version; and the mta-sts and marketing server blocks
removed, as none of those names has a DNS record. Edit it here, not on ruby: the install replaces the live
file whole (showing the diff and keeping a dated backup), so a hand edit on
ruby is lost at the next install.

## The stack

Like Roundcube and PostfixAdmin, the containers are a repository of their own,
`peet/sogode-website` on Forgejo; the playbook fetches its `main` branch itself, so no
clone is needed. What surrounds them on ruby is here.

| Part | Where |
|---|---|
| Compose file, `update.sh`, nginx and PHP configuration, theme, content | `peet/sogode-website` |
| The vhost and the short links | `ruby/` |
| The firewall rule that lets the container call its own site (`WPNET`) | `wireguard/ruby/nftables.conf` |
| What installs all of it | `infra/ansible/roles/outside_host/tasks/wordpress.yml` |
| Settings, dumps, retired files | `/opt/wordpress-sogode` on ruby, not in git |

The project is `wordpress-sogode`, so the volumes `wordpress-sogode_db-data` and
`wordpress-sogode_wordpress` hold the live site, and the stack reuses them.

## Deploying

Run by a person, as everything on ruby is. The playbook fetches the stack
repository's `main` from Forgejo itself, so a change deploys only once it is pushed to
that `main`.

```sh
git -C ~/projects/homelab pull
cd ~/projects/homelab/infra/ansible
ansible-playbook -i inventory/outside.yml outside.yml --ask-become-pass --limit ruby
```

`--check --diff` first shows what would change. The compose file is checked and the
images pulled before anything stops. A change to `theme/` or `content/` alone needs
no restart; one to `nginx/` or `php/` recreates the containers, as they mount single
files. There is no update timer: the owner chose to leave it off.

## The first move

While `docker-compose.yml` is still in `/opt/wordpress-sogode`, the playbook moves
the hand-made stack aside. In order:

1. Copies of the old `nginx/` and `update.sh` go to `retired-2026-12/`.
2. The new files are installed and the new images pulled, while the old stack serves.
3. The database is dumped to `backups/premove-*.sql.gz`, from its own container.
4. The old stack is stopped with its own compose file, without `-v`.
5. The old files move to `retired-2026-12/`, `docker-compose.yml` last.
6. The new stack starts.

`docker-compose.yml` is the mark that the move is not finished, so a run that stopped
halfway can simply be run again. Once it has gone, the move never runs again.

## Rolling back

If the new stack does not come up, `retired-2026-12/` holds the old compose file,
`.git`, `nginx/`, `update.sh` and the rest of the old layout, and
`backups/premove-*.sql.gz` is the dump taken before the stack went down. The volumes
were never touched, so the way back is: `docker compose -f compose.yaml down` (no
`-v`), put the old files back over the new ones, and `docker compose -f
docker-compose.yml up -d`. Restore the dump only if the database itself is wrong.

## Invariants

1. **Logging in needs the home LAN or the VPN.** `wp-login.php` and `xmlrpc.php` allow only
   `snippets/home-lan-allow.conf`. On the home LAN, Themis
   answers sogode.com and www with ruby's tunnel addresses
   (`dns/CLAUDE.md` invariant 5), so a browser there arrives from its LAN
   address and is let in; on the road-warrior VPN it arrives from
   192.168.204.0/24 and is let in too. Everywhere else the name is ruby's
   public address and logins are refused.
2. **Jetpack is given up.** It talks to the site over XML-RPC – about a
   thousand calls a day before this – so closing XML-RPC disconnects it.
3. **The two restricted locations are nested in `location /`**, so they
   inherit its proxy headers. `proxy_pass` is not inherited and is repeated in
   each; change all three together.
4. **The stack's subnet is 172.16.203.0/24, and it has one network.** The firewall's
   `WPNET` names it, so the container may call sogode.com on ruby's public address
   (wp-cron, Site Health). A second network would have no name in the firewall, and
   `docker-dns-sync` gives a container with two addresses no name. Compose cannot
   change a network's subnet under running containers, which is why the first move
   takes the old stack down before the new one starts. It stays inside 172.16.0.0/16,
   the range ruby's firewall gives containers.
5. **The database owns content, and a deploy never touches it.** Pages, posts and
   media are in the two volumes. `content/` reaches ruby with a deploy, but nothing
   loads it into WordPress: that is a separate, manual step.
6. **`.env` is kept, and the playbook never makes one.** It holds `DBNAME`, `DBUSER`,
   `DBPASS` and `WEB_PORT`. The database keeps the password it was made with, so a
   new file would lock WordPress out of its own database. The playbook refuses to run
   without one, and keeps it `root:docker` 0640.
7. **The volumes are never removed.** Nothing here runs `down -v` or removes a volume;
   the first move only stops the old stack.
