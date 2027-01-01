# Moby

CT 108, **192.168.8.27**. Docker container host: engine, compose v2 and
buildx, with the engine's own metrics fronted by nginx on `:9323` and every
container's stdout reaching Loki through the host journal.

It also carries **192.168.8.73 and .74** as extra addresses on `eth0`, because
the stacks that came from the old moby publish their ports on them.

Running here: **nextcloud** (.73), **traefik** (.74) and **xwiki** (behind
traefik), which came from the old moby (192.168.1.25, since retired) on
21 September 2026 and are host-owned; and **n8n**, the one
stack this repo owns, behind the host nginx on .27 as `n8n.peetvandesande.com`
– and **n8n-sogode**, the same stack for Sogode business use as `n8n.sogode.com`
(built 28 October 2026). And **shortproxy**, a proxy on :3128 that takes Shorts
out of YouTube (below).

## Working on this

`root/` mirrors the container filesystem and is the source of truth.
`scripts/bootstrap.sh` creates the container on lenora (run it *on* lenora);
`infra/ansible/apps.yml` pushes the config; `scripts/verify.sh` checks the intent —
that a container actually runs, that the metrics are TLS and reachable only by
Prometheus, and that the journal lands in Loki.

Deploy **after** `ca/scripts/enrol.sh 192.168.8.27 moby` — the nginx in front
of the metrics names the certificate and will not start without it.

## Invariants

1. **`keyctl=1` is not optional.** Docker is the only thing in this lab that
   needs more than the fleet's `nesting=1`: containerd makes kernel keyring
   calls that fail in an unprivileged LXC without it, and the failures surface
   as permission errors inside images rather than as anything naming keyctl.
   `bootstrap.sh` asserts it on every run, not just at create, because a
   `pct set --features` only takes effect on a restart.

2. **Container workloads are Docker's, not Proxmox's.** A stack gets a
   directory under `/opt/stacks/<name>` with its own `compose.yaml` and named
   volumes under `/var/lib/docker`; it does not get its own LXC. A stack this
   repo owns lives in `root/opt/stacks/` and `apps.yml` converges it; the
   three that came from the old moby are host-owned, carry their own secrets,
   and nothing here starts or stops them. The rootfs is
   80G on `ssdpool` and holds images, volumes and build cache alike — grow the
   rootfs rather than bind-mounting bulk storage, unless a stack genuinely
   consumes the media library.

3. **The engine logs through journald, and that is what puts container output
   in Loki.** `daemon.json` sets `log-driver: journald` with the container
   name as the tag; `alloy/` promotes the journal's `CONTAINER_NAME` field to
   a `container` label. Switch a stack to `json-file` and its logs vanish from
   Grafana while `docker logs` keeps working — which is exactly the sort of
   gap nobody notices.

4. **The engine cannot serve TLS, so nginx does.** dockerd binds
   `127.0.0.1:9324` and nginx fronts it on `:9323`, allowing only .53. The
   pattern, and the reasoning, is the same as the three PowerDNS webservers.

5. **`apps.yml` restarts the engine rather than reloading it.**
   `log-driver` and `metrics-addr` are read at daemon start; SIGHUP does not
   pick them up. `live-restore: true` keeps running containers alive across
   the restart, so this is safe once stacks are on here — but it is only safe
   because of that setting. Do not drop it.

6. **The extra addresses are a unit, not interface config.**
   `/etc/homelab-extra-addresses` lists them and
   `homelab-extra-addresses.service` applies them, because `pct` carries one
   address per interface and Proxmox rewrites the container's
   `/etc/network/interfaces` on every start. `docker.service` **Requires** that
   unit: a container publishing on an address that is not there yet does not
   wait, it fails the bind and exits, and compose reports it as a crash that
   names neither the address nor the reason. The unit is `RemainAfterExit`, so
   `systemctl start` on an already-active unit does nothing — use `restart` to
   reapply.

7. **The address is outside the Infrastructure range**, like `lexie` at .24.
   The pool is right and the IP is not; both are recorded that way
   deliberately (`../CLAUDE.md`). Don't renumber without grepping
   `prometheus/root/etc/prometheus/prometheus.yml`, `ca/scripts/enrol.sh`,
   `node-exporter/`, `alloy/` and the DNS zones. The same goes double for .73
   and .74, which are in the range `../CLAUDE.md` pencils in for
   Non-Production: they are inherited from the old host, and every compose
   file here names them literally.

8. **nginx binds 192.168.8.27:80/443, not the IPv4 wildcard.** Docker holds
   those ports on .73 and .74, and Linux will not let a wildcard listener share
   a port with specific ones – so nginx names .27, and has a wait-for-address
   drop-in (`nginx.service.d`) because a specific address can lose the
   cold-boot race. If it does, nginx fails whole and the engine metrics on
   9323 go with it. The drop-in **replaces** the packaged `ExecStartPre`
   rather than appending to it: that is `nginx -t`, which opens the
   listeners itself, so an appended wait never got to run – nginx stayed
   down for 15 hours after the boot of 1 November 2026. IPv6 is `[::]`, which nginx makes v6-only, so it never
   collides. n8n (production) is the `default_server` on .27:443, so `moby.home` answers
   with it.

## n8n

`root/opt/stacks/n8n/compose.yaml`: n8n pinned to a release, plus Postgres,
published on `127.0.0.1:5678` only. `etc/nginx/sites-available/n8n.conf`
terminates TLS with moby's lab certificate, which carries `n8n.home` and
`n8n.peetvandesande.com` as SANs (`FLEET` in `ca/scripts/enrol.sh`).

- **One URL.** `WEBHOOK_URL` is the public name; on the LAN it is
  split-horizon to moby, off it ruby proxies to moby's nginx over wg1
  (`ruby/`, installed on ruby by `infra/ansible/outside.yml`). Through ruby
  only webhooks, forms and their assets are public; the editor and APIs are
  limited to `snippets/home-lan-allow.conf`. On the LAN everything is open,
  and VPN clients count as the LAN: the tunnel's DNS gives them moby too.
- **One proxy hop, both ways.** moby's nginx trusts `X-Forwarded-For` from
  ruby's ranges (`real_ip`) and passes the real client on, so
  `N8N_PROXY_HOPS=1` is right whether a request came via ruby or not.
- **`.env` is the secrets, generated once by `apps.yml`.**
  `N8N_ENCRYPTION_KEY` encrypts every stored credential; regenerating it
  orphans them. It and the `n8n_db` volume are one backup – and there is no
  backup yet.
- **Instance AI's sandbox service** runs in the same stack: `sandbox-api`,
  `sandbox-runner-1` and a one-shot `sandbox-certs`, pinned together to one
  release (n8n's own `get-n8n-compose.yml`). n8n reaches it as
  `http://sandbox-api:8080` on the stack's network and nothing of it is
  published. The runner is **privileged Docker-in-Docker**, root-equivalent
  on moby – which works in this unprivileged LXC with `nesting` and
  `keyctl`. Its three secrets are generated into `.env` once. Bump its tag
  with n8n's, following that file.
- **Task runners and SearXNG** complete that reference stack. Code nodes run
  in the `runners` container (same tag as n8n – bump them together), which
  dials n8n's broker on 5679 inside the stack; SearXNG is Instance AI's web
  search, internal only, with `searxng-settings.yml` enabling its JSON API.
- **n8n trusts the lab CA**, so HTTP Request nodes reach `.home` services
  over TLS: moby's `/etc/homelab-tls/root_ca.crt` is mounted read-only and
  named in `NODE_EXTRA_CA_CERTS`, which adds to Node's public roots. Not the
  image's `/opt/custom-certificates` hook – that sets `SSL_CERT_DIR` to the
  mounted directory alone, dropping the public roots. The `runners` service
  trusts it differently: its launcher passes the runners only an allow-list
  of variables, without `NODE_EXTRA_CA_CERTS`, so it gets
  `NODE_OPTIONS=--use-system-ca` and the root mounted into Alpine's
  `/etc/ssl/certs` under its subject hash – a new root needs a new name.
- **Upgrades are a tag bump** in `compose.yaml` and a deploy. n8n migrates its
  database on start; read the release notes first.
- **`/metrics`** goes through nginx, allowed to Prometheus by both its
  addresses; the `n8n` job scrapes `n8n.home:443`.
- **Mail** goes out as `n8n@peetvandesande.com` through ruby's submission
  port, as Forgejo's does. The password is in
  `homelab-private/n8n/secrets.env` (`SMTP_PASSWD=`) and the mailbox; change
  both, then `apps.yml`, which rewrites it into `.env` every time.

## n8n-sogode

`root/opt/stacks/n8n-sogode/`: the same stack again for **Sogode business
use**, at `https://n8n.sogode.com/` – its own Postgres, encryption key,
sandbox service, task runners and SearXNG, published on `127.0.0.1:5680`
behind `n8n-sogode.conf`. Keep the two compose files in step: they differ
only in the name, port, URLs and mailbox, and `apps.yml` converges both with
one function.

- **The name works from three sides.** Publicly an A/AAAA to ruby (not a
  CNAME – the name also carries its mail domain's MX and SPF), whose vhost
  `ruby/…/n8n.sogode.com` is installed by `outside.yml`;
  in the lab a split-horizon zone on Pythia, with a forward and an `addNTA`
  on Delphi because sogode.com is DNSSEC-signed; on the VPN an `n8n` record
  in ruby's and jennie's own sogode.com zone
  (`outside.yml` too). moby's certificate carries it.
- **Mail is `n8n@n8n.sogode.com`, a mailbox on ruby**, not Office 365, which
  keeps sogode.com itself. `n8n.sogode.com` is its own mail domain: MX to
  ruby, `v=spf1 mx -all`, DKIM selector `mail` signed by ruby, and no DMARC
  record of its own, so sogode.com's `p=reject` applies – which the SPF and
  DKIM alignment satisfy. `shared/ruby-mail-domain.sh n8n.sogode.com
  n8n@n8n.sogode.com` on ruby checks all of it and makes the DKIM key. The
  password is in `homelab-private/n8n-sogode/secrets.env`.
- **Monitored and alerted** like production: the `n8n-sogode` job is in the
  service target-down alert. No backup, as for production.

## shortproxy

`root/opt/stacks/shortproxy/`: **mitmproxy**, as `shortproxy.home:3128`, taking
Shorts out of YouTube for the browsers set up to use it (built 1 January 2027).
Opt-in and for browsers only: the YouTube apps and TVs refuse an intercepting
certificate, so nothing here reaches them.

- **A device opts in with the PAC file**, `https://shortproxy.home/proxy.pac`,
  served by the host's nginx (`shortproxy.conf`, `root/var/www/shortproxy/`).
  It sends `youtube.com`, `www.youtube.com` and `m.youtube.com` to the proxy
  and everything else direct – video streams included, so only pages and page
  data pass through moby. No `DIRECT` fallback: with the proxy down YouTube
  fails on those devices, rather than Shorts quietly coming back. The device
  must trust the lab root (`ca/README.md`, "Trusting the root on a client").
- **What the addon does** (`addon/shortproxy.py`, rules in
  `addon/shorts_filter.py`): refuses every destination that is not YouTube, so
  this is not an open proxy; redirects `/shorts/<id>` to `/watch?v=<id>`;
  answers the Shorts player API (`/youtubei/v1/reel/`) with 403; and removes
  Shorts shelves and items from YouTube's page data, in API responses and in
  the data embedded in pages. Any filtering error passes the page through
  untouched.
- **The stripping follows YouTube's internal names** (`shortsLockupViewModel`,
  `gridShelfViewModel`, `reelWatchEndpoint` and the rest, in sets at the top of
  `shorts_filter.py`). They were right on 1 January 2027 and YouTube renames
  them when it likes. When shelves come back, save a page through the proxy,
  look for what carries `reelWatchEndpoint`, and add the name and a test
  (`moby/tests/`, run by CI). The redirect and the player block do not depend
  on those names.
- **Its CA can impersonate any site** to a device that trusts the lab root: it
  is signed by the root and not name-constrained, by the owner's choice
  (`ca/proxy-ext.cnf`). So the key is generated by the role in
  `/opt/stacks/shortproxy/ca/` on moby and never leaves – it is in no backup
  the repo makes of a secret, and not in Bitwarden. Anyone with root on moby,
  or in the docker group there, holds it. Losing moby means a new request and a
  new signing; suspecting the key means revoking the certificate in
  `ca/rootca/index.txt` and running `ca/scripts/root-crl.sh`, though few
  clients check a private root's CRL – removing trust is the real remedy.
- **Signing takes a person**: `ca/scripts/make-proxy-ca.sh shortproxy` with the
  root key, which writes `root/opt/stacks/shortproxy/ca/shortproxy-ca.crt`.
  The role starts the stack only when that file is in the repo and matches the
  key on moby; until then it is installed and stopped. The certificate runs
  three years.
- **mitmproxy's CA file is key, certificate, lab root**, assembled by the role
  into `confdir/`. The root is needed: mitmproxy sends its CA certificate to
  clients only when the file holds more than one.
- **Host networking**, unlike the other stacks: `shortproxy.home` is a CNAME
  to moby and so has an AAAA, and a browser may arrive over IPv6. It listens
  on :3128 on every address, .73 and .74 included. The proxy runs as uid 3128,
  the owner of `confdir/`, with the image's entrypoint bypassed: that
  entrypoint fails on a group the image does not have (`compose.yaml`).
- **Upgrades are a tag bump** in `compose.yaml`. The image is not Debian's, so
  unattended-upgrades does not patch it. It keeps no state, so there is
  nothing to back up.
- **Logs**: one line per action in Loki, `{host="moby", container="shortproxy-mitmproxy-1"}`,
  as `shortproxy action=refused|redirect|reel_blocked|stripped host= path=`.
  No query strings, cookies or bodies are logged.
- **Monitored** by two blackbox probes from prometheus, both
  `kind="service", service="shortproxy"` and so alerting as
  `lab-service-unhealthy`: the PAC file, and `https://www.youtube.com/shorts/`
  through the proxy, which must come back as the proxy's redirect over a chain
  that verifies against the lab root alone. The second fails when the proxy is
  down, when YouTube is unreachable from moby, and when the CA expires.
- **kidsproxy** is planned as a second stack of the same shape with its own
  CA, name and rules; `make-proxy-ca.sh` takes the name.

## The ad-check stand-in

`etc/nginx/sites-available/adcheck.conf` answers as
**`static.adsafeprotected.com`** with an empty 204 for every request (built
1 January 2027). TF1's site fetches `https://static.adsafeprotected.com/favicon.ico`
and refuses to play when the fetch fails, taking it for an ad blocker; Delphi's
`ads` feed blocks the name, so it always failed.

- **Three pieces, all needed**: Themis answers that one name with moby's two
  addresses (`dns/themis/etc/dnsdist/dnsdist.conf`, "A stand-in for one blocked
  name"); moby's certificate carries the name (`FLEET`); and this site.
- **Chosen over an allowlist entry on Delphi** (the owner, 1 January 2027): the
  real host serves Integral Ad Science's verification scripts, which an
  allowlist entry would let every device load. Here they get an empty answer.
- **Only for devices that trust the lab root.** Another device gets a
  certificate error, which to TF1 is the failed fetch it had before.
- **TF1 names the URL in its page configuration** (`adblock.checkUrl`, in the
  page's embedded data) and can change it. When TF1 complains again, look there
  first; its code's fallback is `https://ads.stickyadstv.com/`.
- **Not logged**, on purpose. The probe `kind="service", service="adcheck"`
  asks for the name from prometheus and wants a 204 under the lab root.

## Job search stacks

Three stacks for the job search pipelines, whose workflows run in the two n8n
stacks and whose profile, CV, prompts and workflow generator live in the
`sogode-jobsearch` and `personal-jobsearch` repos (built 28 October 2026):

- **`jobsearch-sogode`** and **`jobsearch-personal`**: one Postgres with
  pgvector each (`jobsearch-db`), and changedetection.io on `127.0.0.1:5691`
  and `:5692` (UI over `ssh -L`). Each joins its n8n stack's network
  (`n8n-sogode_default`, `n8n_default`) as an external network, so that n8n
  reaches `jobsearch-db` by name. The `jobsearch-` prefix is not decoration:
  both n8n networks already have a `db`.
- **`jobsearch-shared`**: `render` (Pandoc to .docx, Gotenberg to PDF, cover
  letter templates (.ott) filled and converted to PDF, and a YAML-to-JSON
  endpoint, built here from `render/`; bump its image tag to rebuild), Gotenberg, and ntfy on
  `127.0.0.1:5690` behind `ntfy-sogode.conf` as **ntfy.sogode.com**, public via
  ruby (`outside.yml`). render and ntfy join both n8n
  networks; Gotenberg only this stack's own.

- **`.env` per stack, generated once** by `apps.yml`: the database password
  for each instance, and ntfy's two user passwords. ntfy is deny-all; `n8n`
  may publish to `jobs-*`, `peet` may read them, and the users are rewritten
  on every deploy.
- **The schema and n8n side are not deployed from here.**
  `sogode-jobsearch/ansible` loads `sql/schema.sql` into both databases and
  builds each instance's credentials and workflows; on every push, CI does
  the schema and workflows by itself (through `jobsearch-ci`, below, and
  the n8n API). The HMAC key that signs the
  links in the emails lives in each database's `settings` table: losing a
  volume invalidates every link already sent, nothing worse.
- **Embeddings come from metis** (`../metis`, `ollama.home:11434`), allowed
  from moby's address only.

## CI's way in: jobsearch-ci

The Forgejo runner is on lexie (`../forgejo-runner/`); the one thing it can
do here is load the job search schema. **`jobsearch-ci`** is a locked system
account whose only key is that runner's, in `authorized_keys` as
`restrict,from="192.168.8.24",command="/usr/local/sbin/jobsearch-schema"`:
from lexie only, no pty or forwarding, and whatever command is asked for,
`jobsearch-schema` runs instead. That script takes the instance
(`sogode`|`personal`) from `SSH_ORIGINAL_COMMAND` and pipes stdin into that
instance's database with `docker exec … psql`.

- **The account is in the docker group**, which is root-equivalent here,
  because the command needs `docker exec` and there is no sudo. The forced
  command is what stops that from being anything more: never authorise
  another key for it, or loosen the `command=`.
- `apps.yml` reads the key from lexie, so run `infra/ansible/ci.yml`
  first; without it the step is skipped with a message.
- The runner itself ran here briefly on 5 November 2026 before moving to
  lexie. `apps.yml` removes its remains idempotently; `python3-yaml`,
  installed for it, was left.

## Home Assistant is gone

It ran here as `/opt/stacks/homeassistant` on **192.168.8.79**, behind the
host nginx, from September 2026 until 24 September 2026, when it was removed
in favour of a dedicated VM. Deleted with it: the stack and its config volume,
the nginx site and the `map` in `conf.d/websocket-upgrade.conf`, .79 from
`root/etc/homelab-extra-addresses` and from moby's SANs in
`ca/scripts/enrol.sh`, the `homeassistant` Prometheus job and its token, and
the `homeassistant.home` A and PTR records.

Why it moved: the compose file claimed mDNS/SSDP discovery "does not cross the
LXC bridge". That is wrong — `vmbr0` is a plain bridge and a `tcpdump` on
moby's `eth0` sees mDNS on both v4 and v6. What actually blocked discovery was
Docker's bridge network: HA sat in a NAT'd namespace whose only route pointed
at the Docker bridge, so it neither sent to nor received from `224.0.0.251`.
`network_mode: host` would have fixed it in the LXC. The VM was chosen anyway.

Removed with it, in the restart on 24 September 2026: **`mp0`**, which
mounted `/hddpool/media` at `/var/media` read-only for the media browser, and
**`dev0`**, the Sonoff Zigbee 3.0 USB Dongle Plus V2 on `/dev/ttyUSB0`. CT 108
now has neither a mountpoint nor a passed-through device. The dongle is
`10c4:ea60` on lenora, stable as
`/dev/serial/by-id/usb-Itead_Sonoff_Zigbee_3.0_USB_Dongle_Plus_V2_4473157d6d32f1118879f330984367d3-if00-port0`
— a VM takes it as a `qm set --usb0 host=10c4:ea60` passthrough, not a `dev`
entry.

## What came from the old moby

Nextcloud (~22G of volumes), Traefik and XWiki moved here on 21 September 2026,
host to host, along with `/var/backups/sylvie`, which the xwiki backup
containers write to by absolute path. The old moby (192.168.1.25) has since
been retired, so there is no rollback and nothing more to fetch: gotenberg,
baserow and the old n8n went with it (n8n was rebuilt here fresh).

What the move left behind, still true:

- **Nextcloud went from 33.0.3 to 34.0.4 on the way.** The compose file tracks
  `nextcloud:stable-fpm-alpine`, so the first start here pulled the current
  stable and ran its upgrade. It completed clean, but it was not an intended
  part of the move. Pin the tag if that matters.
- **`.lan` names do not resolve from this lab's DNS.** Traefik routes by
  `Host:`, and `nextcloud.lan` and the rest were answered by a Pi-hole that
  went with the old LAN. `dns/` has `nextcloud.home` (.73) and `traefik.home`
  (.74), which is not the same name a browser bookmark uses.
- **The old host's static routes did not come across** (172.31.1.1/32,
  192.168.254.254/32 and 192.168.204.0/24 via sylvie). The router routes
  those now.
- **`xwiki-app-backup` has no `restart:` policy**, so it does not come back
  after a reboot. Left as it is rather than quietly fixed.
