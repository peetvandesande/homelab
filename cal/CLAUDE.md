# cal

Where customers book meetings with Sogode: **cal.diy**, the MIT-licensed
community edition of Cal.com, at `https://cal.sogode.com/`. It runs in Docker on
ruby, in `/opt/cal`, reads free time from the owner's Office 365 calendar and
writes each booking into it.

| Part | Where |
|---|---|
| Compose file, with the Dockerfile in it | `ruby/opt/cal/compose.yaml` |
| nginx site: what is public and what is not | `ruby/etc/nginx/sites-available/cal.sogode.com` |
| What installs all of it | `infra/ansible/roles/outside_host/tasks/cal.yml` |
| Mailbox password, Microsoft app | `homelab-private/cal/secrets.env` |
| Passwords and keys made on ruby | `/opt/cal/.env` |

Three containers: `db` (Postgres), `web`, and `cron`, which calls the task queue
every minute as Vercel's scheduler does for the hosted version.

## Building it

In this order, by a person:

1. **DNS at OVH**: `cal.sogode.com` A 145.239.73.18 and AAAA
   2001:41d0:305:2100::1:3a0e, `MX 10 vps-5ca50660.vps.ovh.net.` and
   TXT `v=spf1 mx -all`. Let's Encrypt needs the addresses. Not a CNAME: a name
   that has one can hold no MX or SPF record beside it.
2. **The mailbox**: add the domain `cal.sogode.com` and the mailbox
   `bookings@cal.sogode.com` in PostfixAdmin, then on ruby
   `sudo ~/homelab/shared/ruby-mail-domain.sh cal.sogode.com bookings@cal.sogode.com`.
   It makes the DKIM key and prints its record for OVH. sogode.com's DMARC policy
   is `reject`, so without that record customers get no mail.
3. **The Microsoft app**, in Entra, App registrations, New registration:
   - Supported account types: **accounts in any organisational directory**.
     cal.diy signs in through Microsoft's `common` endpoint, which refuses a
     single-tenant app.
   - Redirect URI, type Web:
     `https://cal.sogode.com/api/integrations/office365calendar/callback`, and for
     Teams links `https://cal.sogode.com/api/integrations/office365video/callback`.
   - API permissions, Microsoft Graph, delegated: `User.Read`,
     `Calendars.ReadWrite`, `offline_access`, and for Teams
     `OnlineMeetings.ReadWrite`. Then grant admin consent.
   - A client secret. Copy its **Value**, not its ID, and note when it expires.
4. **Secrets**: fill `homelab-private/cal/secrets.env`, then
   `infra/scripts/vault.py import cal/EMAIL_SERVER_PASSWORD cal/MS_GRAPH_CLIENT_ID
   cal/MS_GRAPH_CLIENT_SECRET`, before the branch merges.
5. **Deploy**, below, jennie first. The first run builds the image on ruby,
   which takes about 20 minutes; later runs take one.
6. **First visit**, from home or the VPN: `https://cal.sogode.com/auth/setup` makes
   the administrator. **The username has to be `peet`** (invariant 2). Then set the
   time zone under Settings, General: it starts as London.
7. **Connect the calendar**: Apps, Outlook Calendar, Install, and sign in with the
   Office 365 account. Under Settings, Calendars, choose the calendars checked for
   conflicts and the one bookings go to.
8. The booking pages' links to `https://sogode.com/terms/` and
   `https://sogode.com/privacy/` need those two pages in WordPress.

To put it on sogode.com, take the code from an event type's Embed button.
The site may be framed by sogode.com only.

## Deploying

```sh
git -C ~/projects/homelab pull
cd ~/projects/homelab/infra/ansible
ansible-playbook -i inventory/outside.yml outside.yml --ask-become-pass --limit ruby --tags cal
```

`--tags cal` runs this part alone, with the firewall it needs; its nginx site is under `sites`. Leave it off to converge all of ruby.

## Upgrading

Nothing updates this by itself: upstream publishes neither images nor, since
v6.2.0 in March 2026, releases. Look at `https://github.com/calcom/cal.diy`'s
commits and security advisories now and then. To upgrade, change the commit in the
compose file, in the image's tag and the build context, compare the Dockerfile
there with upstream's, and deploy. The role builds the new image while the old one
serves, dumps the database to `/opt/cal/backups`, and then switches.

Each image takes about 8 GB and the build cache more, so clear out the old ones once
a new version has settled.

To go back, deploy the previous commit. Its image is still on ruby, but the
database has been migrated, so restore the dump first.

## Invariants

1. **The internet gets an allow-list of paths, never a deny-list.** The app serves
   every page under a language prefix as well (`/fr/auth/login`), so closing paths
   one by one would miss some. nginx also refuses encoded slashes and dots, which
   it and the app could read differently.
2. **The owner's username is in that list.** The public location names `/peet`.
   Rename the user and the booking pages are closed to customers.
3. **`CF-Connecting-IP` and `True-Client-IP` are emptied by nginx.** The app
   believes them before `X-Forwarded-For`, and limits bookings by address.
4. **The subnet is 172.16.202.0/24, and there is one network.** ruby's firewall
   keeps that range out of the WireGuard tunnels, so a break-in here does not reach
   home, and it has to stay inside 172.16.0.0/16 to submit mail.
5. **`/opt/cal/.env` and the database are one backup.** `CALENDSO_ENCRYPTION_KEY`
   reads the credentials in it. Both are in OVH's daily backup of ruby.
6. **The client secret expires**, after two years at most. From then on the app
   cannot read the calendar. Make a new one in Entra, change it in
   `secrets.env`, import it and deploy.
7. **Mail goes to 192.168.254.254 by address, with the certificate checked against
   `mail.peetvandesande.com`.** The app's mail library asks DNS itself and ignores
   `/etc/hosts`, and in DNS that name is ruby's public address, where submission is
   closed. With the name there, each booking is saved but the customer's page hangs
   until nginx gives up, and nobody gets mail.

## Monitoring

jennie loads the booking page from outside, which needs the database, and checks
that the login page stays closed (`outside-probe-failing`). Neither notices a lost
Microsoft connection: the page still loads, with every working hour free.
