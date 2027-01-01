# Homelab

Proxmox VE 9.2 running Debian 13 LXC containers. Containers are the default
unit of deployment — only reach for a VM if something genuinely cannot run in
one.

`pct list` on the host is the source of truth for what exists. Don't trust an
inventory written down here; this file records *conventions*, not state.

## Host

- `lenora`, **192.168.8.21**, web UI on :8006
- 2 x Intel Xeon Gold 6262V, 256GB RAM
- Template: `local:vztmpl/debian-13-standard_13.6-1_amd64.tar.zst`

## Router

The LAN is routed by a **GL.iNet GL-BE14000 running OpenWrt**, at
**192.168.8.1**. It replaced an Orange Livebox in October 2026, which is why
this lab is on 192.168.8.0/24 — that is the GL-iNet default range, kept rather
than fought.

- **The router's DNS is load-bearing for routing, not just names.** Policy-based
  routing sends traffic into a WireGuard tunnel by *destination IP*, and the
  only thing that fills those ipsets is the router's own dnsmasq, from the
  answers it returns. So a name under a domain policy has to be resolved by the
  router or the tunnel is never used. `dns/` handles this by shunting exactly
  those names back to the tunnel's dnsmasq instance — read `dns/CLAUDE.md`
  invariant 11 before changing anything about who resolves what.
- **DHCP pool is .100-.239** (`dhcp.lan.start=100`, `limit=140`). Every lab
  host sits **below .100**, outside the pool, as a static reservation keyed by
  MAC. Keep it that way: a reservation inside the pool races the dynamic range.
- **`.240-.254` is for client devices that need a stable address** but are not
  lab hosts — anything named in a DNS policy set, which stops working the
  moment the device's address drifts, and the Brother printer, so a client set
  up by address keeps finding it. The Apple TV is at .242, switched between France and
  the UK from Home Assistant – `appletv-uk/`. The pool was narrowed from
  `limit=150` to make room: at .100-.249 this range was *inside* it. Below .100
  stays for servers and services.
- **Reservations are the source of truth for lab addressing.** They live on the
  router (`uci show dhcp`), not in this repo. When you add a container, add the
  reservation first — see the Container defaults below.
- **Three other networks hang off it**, each with its own .100-.249 pool:
  `guest` (192.168.9.0/24) and `iot` (**192.168.10.0/24, VLAN 10**), plus the
  ONT management net on 192.168.11.0/24. VLAN 10 arrives at lenora **tagged on
  the same uplink as the untagged LAN**, so a guest joins it with `tag=10` on
  `vmbr0` and Proxmox builds `vmbr0v10` for it — vmbr0 itself is a traditional
  bridge and must stay that way unless you are ready to bounce every container.
  Nothing in the lab uses `tag=10` today. Two things to know if you add one:
  Proxmox applies a `net` change to the config but **not to the running VM**, so
  the guest needs `echo 1 > /sys/bus/pci/rescan` or a power cycle to see an
  added NIC and keeps a removed one until it restarts; and the guest keeps the
  NetworkManager profile after the NIC goes, which is what lets a restored NIC
  come straight back up.
- **A watchdog keeps the WAN honest.** A PON re-registration can leave the
  Orange session dead one way while the router still holds a valid lease and
  reports the interface up – it cost 88 minutes on 23 October 2026. Nothing in
  the router's own view says so, because the SFP port never loses carrier, so
  `wan-watchdog/` probes out of the WAN device and runs `ifup` when it is up
  but dead. `router/ORANGE.md`, "A dead session behind a live interface".
- **A second watchdog clears stale Wi-Fi station entries.** The mt7990 driver
  leaks one on an MLO teardown, leaving a client associated but carrying no
  traffic; `wifi-watchdog/` spots the driver's `sta not found` lines and
  deauths just that address through hostapd. `wifi reload` does not clear it.
- **Orange holds upstream data tagged PCP 6 to ~5 Mbit/s.** The WAN map tags
  everything the router's CPU sends PCP 6 (DHCP needs it), which until
  2 November 2026 capped both WireGuard tunnels' uploads at ~4 Mbit/s and gave
  the whole house second-long latency while one ran. An nft chain on the router
  moves that traffic to PCP 0 – `router/CLAUDE.md` invariant 13.
- **`router/` documents it; it holds no config.** The device's settings live in
  `uci`, written by the GL.iNet web UI, so a mirror here would be a second
  source of truth that always loses. What `router/` records is the part
  `uci show` cannot tell you — which settings the rest of the lab depends on,
  and which ones silently break something. Read `router/CLAUDE.md` before
  changing anything on the device. `router/ORANGE.md` covers the fibre WAN.
- **The router's two WireGuard tunnels go to ruby and jennie**, two OVH servers
  outside the lab. `wireguard/` holds that design, now live. Road-warrior
  clients land on ruby and reach the whole lab from there, the Proxmox SDN
  on 192.168.32.0/21 included – it is a second prefix behind the router and
  has to be named separately from 192.168.8.0/21 everywhere it appears.

## Secrets outside the repo

This repo is public. Bitwarden Secrets Manager holds every secret, and
`infra/scripts/vault.py` rebuilds the local copies from it – `infra/README.md`,
"Secrets". A new secret needs a line in `infra/secrets/manifest`. Besides the
gitignored `secrets.env` files, those copies live in `~/projects/homelab-private/`:
WireGuard keys and filled configs, the Orange WAN credentials, and the mail
passwords for Forgejo and both n8n stacks, Grafana's and the responder's alerting
secrets, and the CA's passphrases – each in `<service>/secrets.env` there,
read by that service's deploy script. Jellyfin's API key is there too, for use by hand
(`jellyfin/CLAUDE.md`, "API key").

## Autonomy programme

`infra/README.md` holds the intent, decisions and task list for moving this
estate to OpenTofu, Ansible and GitOps and then making it run itself. Check any
change to that work against it, and finish each task with a checkpoint.

**This repo's primary is Forgejo** (`origin`, private). Every push is checked on
`talos`, and only a passing run on `main` publishes to GitHub, which is public.
Push to Forgejo, never to GitHub directly.
`main` is protected, so changes land by pull request once the checks pass –
`infra/README.md`, "Changing main".

## Storage

Three ZFS mirrors. The pool names and the Proxmox storage IDs are not the same
thing, which trips people up:

| Pool      | Devices          | Storage IDs          | Use                                    |
|-----------|------------------|----------------------|----------------------------------------|
| `rpool`   | 2 x 256GB NVMe   | `local`, `local-zfs` | Proxmox boot; templates/ISOs in `local`|
| `ssdpool` | 2 x 480GB SSD    | `ssdpool`            | **container rootfs — the default**     |
| `hddpool` | 2 x 18TB HDD     | `hddpool`, `isos`    | bulk data                              |

Put container rootfs on `ssdpool`. Every container does this today except
navidrome, which is on `local-zfs` and is the odd one out rather than a pattern
to copy.

Bulk data stays on `hddpool` and is **mounted into** containers rather than
copied in — the media dataset `/hddpool/media` is mounted as `/var/media`,
read-only wherever the container only consumes it:

```
--mp0 /hddpool/media,mp=/var/media,backup=0,ro=1
```

lenora also **exports `/hddpool/media` over NFS to 192.168.8.0/24** for hosts
that are not containers on it; `proxmox/root/etc/exports` owns that. It is not
how containers here get the data — an unprivileged LXC cannot mount NFS.

## Container defaults

Every container is unprivileged, nesting-enabled and starts at boot:

```
--unprivileged 1 --features nesting=1 --onboot 1 --ostype debian --arch amd64
--rootfs ssdpool:<size>
```

- **No root password.** Import `~/Documents/sshkey.pub` (path on the
  workstation) via `--ssh-public-keys` at create time; root SSH is key-only
  thereafter. `shared/sshkeys.pub` is the repo's copy of that file, and
  `fleet.yml` adds every key in it to each enrolled host, so a new computer goes
  there – `fleet/CLAUDE.md`, "SSH keys".
- **IPv4 by DHCP reservation, not static** — pass `ip=dhcp` in `--net0` and
  no `gw=`. The router holds a reservation per MAC, so the address is stable
  and services may still bind to it. **lenora is the one exception**: its
  address is static in `/etc/network/interfaces`. Add the reservation on the
  router *before* starting the container, or it lands in the dynamic pool.
- **IPv6 is SLAAC, and `--net0` should carry no `ip6=` at all.** Omitting it
  does *not* forgo IPv6, which this file claimed until 25 October 2026:
  `accept_ra` is on by default, so the kernel takes the ULA and the GUA from
  the router's RA with no help from ifupdown. prometheus and grafana had always
  run that way, which is what disproved it. `ip6=auto` is actively harmful —
  see below. The prefix is delegated by the router and changed with it, so
  confirm the current one rather than trusting a value written down.
- **A DHCP container's `/etc/hosts` maps its own FQDN to `127.0.1.1`**, not to
  its LAN address: Proxmox writes the real address there only when `net0`
  carries a static `ip=` (`PVE/LXC/Setup/Base.pm`). So `<name>.home` resolves
  to loopback *on the container itself*, and anything reaching a host by name
  from inside one talks to itself. Address by IP, as the rest of this repo
  does. `ca/scripts/verify.sh`'s end-to-end issuance check is the one place
  that does not, and it fails for this reason.
- **Leave `--nameserver` unset** so the container inherits the host's resolver,
  unless it is part of the DNS stack itself.
- Always pass `--pool`.

**Never put `ip6=auto` back.** Proxmox turns it into `iface eth0 inet6 auto`,
and Debian's ifupdown implements that by running `dhclient -6` as well as
accepting RAs. The router runs **no DHCPv6** by design (`ra_flags none`,
DHCPv6 disabled), so those solicits are never answered and
`networking.service` never leaves `activating`. Addressing is unaffected — the
addresses come from the RA — which is exactly what makes it hard to notice.

It was removed from all eleven containers on 25 October 2026. Each is now
`iface eth0 inet dhcp` alone, holds its ULA and GUA, and runs one `dhclient`
for IPv4 and none for IPv6. Dropping it preserves the hwaddr, which matters
more than the rest of the change: the DHCP reservation, the SLAAC ULA in every
certificate, and the router's by-MAC DNS exemptions for delphi and hermes all
key off it.

The reason it survived so long is worth keeping even though the cause is gone.
`networking.service` has `TimeoutStartSec=infinity`, so a wedged one **never
fails** — and `systemd-unit-failed` in `grafana/` only sees units that fail. A
unit stuck in `activating` forever is invisible to this lab's monitoring in a
way a crashed one is not, and anything keying off `is-system-running` reads a
healthy container as still booting. Nothing alerts on that today.

Services bind to specific IPs, and in an LXC with ifupdown
`network-online.target` is reached *before* `eth0` has its address. DHCP widens
that window, so this now applies to every container, not just the DNS stack: if
a service binds to its own address rather than the wildcard, give it a systemd
drop-in that waits for the address — otherwise it will intermittently fail to
bind on cold boot. See `dns/*/etc/systemd/system/*.d/wait-for-address.conf`
for the pattern, including the leading `+` needed to escape unit sandboxing.

## Pools, IDs and addresses

Pool names are **case-sensitive and exact** — `Non-Production`, not
`Non-production`. `pct create --pool Non-production` fails.

| Pool             | Container IDs | IP range              |
|------------------|---------------|-----------------------|
| `Infrastructure` | 100-199       | 192.168.8.50-.59      |
| `Production`     | 300-399       | 192.168.8.60-.69      |
| `Non-Production` | 200-299       | 192.168.8.70-.79      |

Non-Production's range was confirmed on 12 December 2026, when daedalus took
VM 200 and .70. Moby's .73 and .74 sit inside it (below), so skip those.
Production's range was confirmed on 12 November 2026, when glpi took .63
(.60-.63 used).

Three things to be aware of:

- **The Infrastructure IP range is nearly gone** (.50-.57 used) while its ID
  range has 93 free slots. The ranges are badly matched in size; widen the IP
  allocation before it bites.
- **`lexie` (CT 100) sits at 192.168.8.24 and `moby` (CT 108) at
  192.168.8.27**, both outside the Infrastructure range they are pooled into.
  Moby additionally answers on .73 and .74 for the stacks it publishes,
  inside the range pencilled in for Non-Production. Existing anomalies —
  don't take them as precedent, and don't "tidy" them without asking.

  **Lexie is in `FLEET`** since 26 October 2026, so it holds a certificate, is
  scraped and ships logs like the rest. Until then it was outside, and had
  `proc-fs-nfsd.mount` and `run-rpc_pipefs.mount` failed – an unprivileged LXC
  cannot mount either – which nothing in the lab could see. They were NFS
  remnants of the migration, not something lexie needs: the NFS server, client
  and rpcbind were purged and the masks removed, so there is nothing to
  reapply after a rebuild. (Both units are active and required on *lenora*,
  which exports `/hddpool/media`, so they still must not go in
  `fleet/masked-units`.) Its `postfix` listens on loopback only and was left.

  **Lexie also runs the alert responder**, a dedicated `responder` account that
  investigates alerts read-only. `responder/CLAUDE.md`. And the **Forgejo
  Actions runner**, as its own `forgejo-runner` account: host jobs for peet's
  repositories, whose only reach beyond lexie is a forced-command key on moby.
  `forgejo-runner/CLAUDE.md`. Neither runs as `peet`, whose key the lab
  accepts everywhere.

  **Lexie also runs the service desk** (`servicedesk/CLAUDE.md`), as a `service-desk`
account on :9097: it turns Grafana alerts into GLPI tickets and works each through the
runbook engine, a small model, the responder and then the owner. Built but not yet
receiving Grafana's alerts. A ticket assigned to `homelab-agent` in GLPI gets an
implementation plan instead, written read-only and filed as a change – "Planning a request" there.
Where the desk is set to it, a request goes to that agent by itself and comes back as a pull
request for the owner to approve – "Carrying a request out". An alert solved three times in thirty days
for one target is a problem, and so are three tickets on one application whose lines fell short for want of
the same kind of thing; both are noted in shadow for now – "Problems". What the owner's words showed a line lacked is kept as a note
for the next run on that application, in a private repository of the agent's own – "The agent's own view".

**Lexie also runs `change-merge`**, as its own `change-merge` account: it opens a GLPI change for every
  pull request, merges the pull request once the owner has approved its change, closes the change once the
  action log shows the merge applied, and holds the one Forgejo token on lexie that can write to this
  repository. For a pull request the agent did not write it asks the responder to read the diff, and puts
  what it says on the change as advice, which approves nothing. `servicedesk/CLAUDE.md`, "Merging on approval".

**Lexie also runs the runbook engine**, as a `runbook` account that matches
  alerts against exact rules and, in shadow mode, only records what it would do.
  `runbooks/CLAUDE.md`.
- **`homeassistant` (VM 302) is at 192.168.8.90**, pooled into Production
  but outside its range, by choice. It is one of two VMs, with `hermes`:
  Home Assistant OS, UEFI (OVMF, Secure Boot keys not enrolled – HAOS will
  not boot with them), with the Sonoff Zigbee dongle passed through as `usb0`. Its address
  is set inside HAOS (`ha network update`), not by Proxmox. Music Assistant
  runs there as a Supervisor app (`d5369777_music_assistant`, host network,
  :8095). It is **on the LAN only** — a second NIC on VLAN 10 was tried in
  October 2026 and removed again, by choice. It serves HTTPS on **:443** off
  the lab CA; `homeassistant/` owns the certificate and its renewal.

## DNS

A three-container PowerDNS stack lives in `dns/` — see `dns/CLAUDE.md` and
`dns/README.md`. What matters at this level:

- **Internal domain is `home.`**, served authoritatively by Pythia
  (`pythia.home`). Reverse zone `8.168.192.in-addr.arpa.`.
- **`ca.peetvandesande.com` is overridden internally** to point at pistis
  (`pistis.home`), because the CA's certificates name it. Split-horizon on a
  DNSSEC-signed domain needs three coordinated pieces — read `dns/CLAUDE.md`
  invariant 5 before touching it.
- **`mail.peetvandesande.com` is overridden internally too**, to ruby's wg0
  addresses 192.168.204.254 and `fd33:5692:1834:204::254`, because ruby serves
  mail only over the tunnel — and submission (587/465) only on wg0, so the
  dummy0 addresses this named until 23 October 2026 fetch mail and refuse to
  send it. Same three pieces, same invariant 5. An AAAA here must answer over
  the tunnel or it hangs clients; check before changing it.
  **`ruby.peetvandesande.com`** is overridden to ruby's dummy0 addresses
  192.168.254.254 and `fd33:5692:1834:254::254`, so the LAN reaches ruby's
  nginx admin pages over the tunnel, where they are allowed.
  **`sogode.com`** and `www` get the same dummy0 addresses, for WordPress
  logins, but from a rule on Themis covering A and AAAA only: it is an apex
  with mail records, so a zone would hide them (same invariant 5).
  **`git.sogode.com`, `itsm.sogode.com`, `n8n.peetvandesande.com` and
  `n8n.sogode.com`** go the other way: publicly they are ruby, which
  reverse-proxies them home, and inside they resolve to forgejo, glpi and
  moby directly. See "Public services" below.
- **When you add a container, add its A and PTR records** to
  `dns/pythia/var/lib/powerdns/zones/`, bump both serials, and run
  `infra/ansible/dns.yml`.
- **Clients use Themis.** `dhcp.lan.dhcp_option` is `6,192.168.8.50`, with
  `15,home`. The first attempt at this, in early October 2026, was reverted on
  9 October because sending clients straight to Themis stopped the router
  seeing the queries its domain-based VPN routing depends on; the shunt in
  `dns/CLAUDE.md` invariant 11 fixes that, and the cutover was redone on
  11 October 2026 (`dhcp.bak-2026-10-11-themis-cutover` on the router).
- **The DNS stack itself stays on the router (192.168.8.1)**, via a dnsmasq
  `dnsinfra` tag on the themis, delphi and pythia reservations. Pointing Delphi
  at Themis would loop, and it could not resolve at boot. The tagged option
  wins over the LAN-wide one because it is more specific — verify that with a
  throwaway `dhclient -1 -sf /bin/true -lf ...` if you ever change it. It is
  the same value as the LAN-wide option today, which makes it look redundant;
  it is not, and it has to stay when the LAN moves back to Themis.
- **Two router settings must stay off**, both of which would break the stack:
  `noresolv` plus `server=192.168.8.50` on the main dnsmasq (Themis forwards
  the VPN policy domains *to* the router, so that is a loop), and the force-DNS
  redirect, which would hijack clients' queries to `.50` back to the router.
- **Outgoing DNS that is not Themis is rejected at the router** — :53 and :853
  from every LAN zone, and the well-known public resolvers on :443 — so DoT,
  DoQ, DoH and hard-coded resolvers all fail fast and clients fall back to
  Themis. Delphi and hermes are exempt from the :53 rule **by MAC**, because
  both recurse themselves; rebuild either with a new MAC and its recursion
  stops. `router/CLAUDE.md` invariant 10. The names of DoH resolvers are blocked
  on Delphi as well (`doh` feed, default set); Themis answers the Firefox
  canary NXDOMAIN.
- **Pythia is the only authority for `home.`** The router forwards `home.` and
  `8.168.192.in-addr.arpa` to it and no longer names its own DHCP leases into
  the zone. It did both for a while, and odhcpd was injecting AAAA records for
  addresses pythia had never heard of. The cost is that dynamic clients get no
  automatic `.home` name; give anything that needs one a record in `dns/`.
- **Themis is advertised over IPv6 too**, since the IPv6 rollout. dnsdist
  listens on its ULA as well as `192.168.8.50` for :53, :853 and :443, and the
  RA carries that ULA as RDNSS (`dhcp.lan.ra_dns='1'` plus `dhcp.lan.dns`).
  This was IPv4-only until then, on the grounds that an IPv6 resolver could
  only be a bypass of Themis — the bypass was the *router*, not the family, and
  the fix was to advertise Themis rather than nothing. The router's outgoing-DNS
  rejects were family-agnostic from the day they were written, so there was no
  hole to close. **Both router options go together**: `ra_dns='1'` with
  `dhcp.lan.dns` empty advertises the router itself —
  `router/CLAUDE.md` invariant 12. DHCPv6 stays disabled and `ra_flags` stays
  `none`; addressing is SLAAC from RA, which is all `ip6=auto` needs.

## Backups

`sally` (`sally.home`) is a bare-metal Proxmox Backup Server, the lab's backup
destination. It is enrolled with the CA but kept out of `FLEET`, so the fleet's
automation does not reach it – `sally/CLAUDE.md`.

The **off-site copy** of what cannot be rebuilt – lexie's photos and videos,
Nextcloud and Forgejo – goes nightly by restic to an Object Lock bucket at
Hetzner, so malware in the lab cannot delete it – `offsite/CLAUDE.md`.

ruby and jennie are backed up by OVH's nightly snapshots. ruby's mail, sites and
databases also go off-site, to a bucket of its own that shares no key with the lab's.

## Docker

Container workloads that are not worth an LXC run on `moby` (CT 108,
`moby.home`) — Docker Engine with compose v2, one directory per stack under
`/opt/stacks`. See `moby/CLAUDE.md`. Nextcloud, Traefik and XWiki moved here
from the old moby at 192.168.1.25 in September 2026; that machine has since
been retired, and nothing else from it was kept.

Moby also holds **192.168.8.73 and .74** as extra addresses on `eth0`, one
per published stack, carried over so the migrated compose files did not have
to be rewritten. They are applied by a unit that `docker.service` requires,
not by interface config — Proxmox rewrites that on every start.

Moby has no mountpoint of its own. It carried `/hddpool/media` at `/var/media`
for Home Assistant until that moved to a VM in September 2026. A stack there
that wants bulk data gets it the same way the media containers do — the `mp0`
bind mount, not lenora's NFS export: an unprivileged LXC cannot mount NFS.

Reach for a container on moby when a service ships as an image and wants
nothing from the host; reach for an LXC when it wants to look like a machine.

**n8n** is the first stack the repo owns there (`moby/root/opt/stacks/n8n`,
converged by `infra/ansible/apps.yml`), behind moby's host nginx on
192.168.8.27:443, built fresh rather than migrated. The stack includes n8n's sandbox
service for Instance AI, which runs a privileged Docker-in-Docker runner.

**shortproxy** (`shortproxy.home`, a CNAME to moby) is a stack there too:
mitmproxy on :3128, which takes Shorts out of YouTube for browsers that opt in
through `https://shortproxy.home/proxy.pac`. It decrypts YouTube with a CA of
its own, signed by the lab root and able to sign for any name, whose key is on
moby alone – `moby/CLAUDE.md`, "shortproxy". A `kidsproxy.home` of the same
shape is planned.

## Public services

These lab services are published through ruby, each by **one name that
works from both sides**:

| Name | Origin | Public via ruby |
|---|---|---|
| `git.sogode.com` | forgejo (CT 303, `forgejo.home`) | everything but `/metrics`; :22 is forgejo's sshd via a stream proxy |
| `n8n.peetvandesande.com` | n8n on moby | webhooks, forms and their assets; the editor only from `home-lan-allow.conf` ranges |
| `n8n.sogode.com` | n8n-sogode on moby, for Sogode business use | the same as `n8n.peetvandesande.com`; also a mail domain on ruby (`moby/CLAUDE.md`, "n8n-sogode") |
| `itsm.sogode.com` | GLPI on glpi (CT 304, `glpi.home`) | nothing: the UI only from `home-lan-allow.conf` ranges, `status.php` for jennie's prober; also a mail domain on ruby (`glpi/CLAUDE.md`) |

Publicly each name is a CNAME to ruby, whose nginx terminates TLS with a Let's
Encrypt certificate and proxies over wg1 to the origin, verifying the origin's
lab-CA certificate. Inside the lab the same name is split-horizon to the
origin itself (`dns/CLAUDE.md` invariant 5), whose lab certificate carries it
as a SAN – so the LAN never round-trips via OVH, and a device that does not
trust the lab CA warns on the LAN only. VPN clients get the same inside
answer from the tunnel's DNS (ruby's and jennie's BIND, installed by
`infra/ansible/outside.yml`), so they too reach the origin
directly and n8n's editor is open to them. The services have to know themselves
by one URL (Forgejo's `ROOT_URL`, n8n's `WEBHOOK_URL`), which is why it is
this rather than separate `.home` and public names.

The ruby half lives with each service (`forgejo/ruby/`, `moby/ruby/`, `glpi/ruby/`) and is
installed by `infra/ansible/outside.yml`, listed in `outside_host_vhosts`, which
also issues each site's certificate. Because ruby's public :22 is
Forgejo's (`forgejo/CLAUDE.md` invariant 8), **ruby itself takes SSH over the
VPN only**. Forgejo and GLPI are backed up off-site (`offsite/`); n8n is not.

**`cal.sogode.com`** is the exception: cal.diy, where customers book meetings
against the owner's Office 365 calendar, runs on ruby itself. The internet gets the
booking pages; login and settings are for `home-lan-allow.conf` ranges, so inside the
name is ruby's tunnel address – `cal/CLAUDE.md`.

## ITSM

`glpi` (CT 304, `glpi.home`) runs **GLPI**, the lab's ITSM suite – assets,
tickets, changes and problems – as `https://itsm.sogode.com/`, split-horizon to
glpi inside the lab. It is the first guest created by OpenTofu rather than
imported. Its mail is `helpdesk@itsm.sogode.com`, a mailbox on ruby: GLPI sends
through ruby's submission port and opens tickets from what arrives there, both
over the tunnel. See `glpi/CLAUDE.md`.

Every enrolled host runs the **GLPI agent**, sending its inventory there once a
day – `glpi-agent/CLAUDE.md`.

## Mail

`hermes` (VM 109, `hermes.home`) runs **mailcow** for the Proxmox labs, so
their made-up customers have mailboxes to read in SOGo at
`https://hermes.home/SOGo/`. It is a VM because mailcow does not support LXC.
It is cut down to Rspamd plus webmail – no ClamAV, Olefy, full-text search or
ACME – and the lab CA supplies its certificate.

**ruby's own webmail**, for the real mailboxes, is Roundcube at
`https://mail.peetvandesande.com/`: a Docker stack from its own repository,
`peet/roundcube`, installed by `outside.yml`. See `roundcube/CLAUDE.md`.
Its domains, mailboxes and aliases are managed in **PostfixAdmin**, another such
stack, `peet/postfixadmin`, on ruby's own MariaDB – `postfixadmin/CLAUDE.md`.

Lab hosts on 192.168.32.0/21 (and lenora, for SDN zones that SNAT) relay
through `hermes.home:25` without authentication. **Nothing leaves by
default**: mail for a domain hermes does not host bounces. A domain that really
must go out is routed via ruby with a mailcow transport map. See
`hermes/CLAUDE.md`.

## Windows

`daedalus` (VM 200, `daedalus.home`) is a **disposable Windows 11 VM** for
building the Rust projects' MSIs with WiX. It is off unless in use, and a clean
reinstall is one `scripts/tofu.sh apply -replace=...` that installs everything
unattended. It is not in `FLEET` and not monitored, by design – `daedalus/CLAUDE.md`.

## GPU

`metis` (VM 110, `metis.home`, `ollama.home`) has the **Quadro P2200**
passed through and runs Ollama for the job search pipelines on moby. The card
used to be uc1-worker-1's; it can be attached to one running VM at a time, so
`gpu_worker` in `uc1-lab/terraform.tfvars` stays false while metis has it.
Its utilisation, VRAM, temperature and power are in the `homelab-fleet`
dashboard's "GPU (metis)" row, from `nvidia_gpu_exporter` on metis.
See `metis/CLAUDE.md`.

## Monitoring

Prometheus (`prometheus.home`) is used for **all** monitoring; Grafana
(`grafana.home`) for dashboards and alerting. Six dashboards are provisioned
from `grafana/` — `homelab-dns`, `homelab-fleet`, `homelab-router`, `homelab-actions`,
`homelab-visits` and `homelab-servicedesk` — with
the alert rules in groups `dns`, `fleet` and one per concern beside them. The
router and the ONT in it cannot run node-exporter, so lenora collects both into
its textfile collector – `router-metrics/`. Alerts are delivered to
**Home Assistant**, which pushes them to the phone (critical alerts break
through Do Not Disturb) — `grafana/CLAUDE.md`, "Delivery" — and to the **service desk**,
which makes each a GLPI ticket and leaves only what needs a person for the phone. That path runs over
the home connection, so it cannot report a home outage; a heartbeat rule pings
**Healthchecks.io** every 5 minutes instead, and that alerts from outside when
the pings stop – `grafana/CLAUDE.md`, "Heartbeat". ruby and jennie probe
each other's public side with blackbox exporters, scraped over the tunnels –
`outside/`; a blackbox exporter on prometheus probes the internet, the tunnels, DNS
end to end and every lab certificate – `prometheus/CLAUDE.md` invariant 7. Loki (`loki.home`) is the log
store, wired into Grafana as a datasource. Every enrolled host ships its
systemd journal to it via Grafana Alloy (`alloy/`, one directory for every
enrolled host, like `node-exporter/`); query by `{host="<name>"}` in Grafana.
ruby and jennie ship theirs over the tunnels too, as `{host="ruby"}` and
`{host="jennie"}`, so ruby's mail logs are searchable there – `alloy/CLAUDE.md`,
"ruby and jennie".
The router cannot run Alloy, so it sends syslog to Loki's own Alloy over UDP
instead, as `{host="router"}` – `loki/CLAUDE.md`, `router/README.md` "Logs".

**Code scanning on the GitHub mirror** is read back every 15 minutes by a
poller on lexie, so each finding becomes a Grafana alert naming the rule, file
and line – `github-alerts/`.

A **weekly report** goes out from lexie every Monday morning, covering the
whole estate – incidents, automated actions, backups, every host, mail and web
on ruby – with Claude's interpretation at the top: smooth sailing, or what needs
attention and why – `estate-report/`.

**Visitors to sogode.com and cal.sogode.com** are counted every night on lexie from
ruby's access logs, and only the totals are kept, for good, so years can be compared
in the `homelab-visits` dashboard – `web-visits/`.

**Prometheus config now lives in `prometheus/`, not on the host.** Editing
`/etc/prometheus/prometheus.yml` on prometheus directly will be overwritten by the
next deploy.

**Fleet-wide host hygiene lives in `fleet/`** — units masked on every host, and
anything else that belongs to no single service. `fleet/scripts/verify.sh`
answers "is the fleet clean?" and asserts no host has a failed unit;
`infra/ansible/fleet.yml` reapplies it to one host after a rebuild. It
reads the host list from `ca/scripts/enrol.sh` rather than keeping a fourth
copy. Today it masks `openipmi.service`, which was the fleet's only failed unit
and made the `systemd-unit-failed` alert useless — see `fleet/CLAUDE.md`.

**Automatic security patching lives in `apt/`** — unattended-upgrades on every
enrolled host, restricted to the Debian security origin, which is what
keeps Proxmox, Docker and mailcow upgrades a manual act. Nothing is restarted
unattended, and only lenora, ruby and jennie reboot – for a security update,
after a backup, before 06:00 (`apt/CLAUDE.md`, "Security reboots"); the rest
of that gap is published as a metric instead. There is
deliberately **no apt cache or proxy**: the bandwidth it would save is a
rounding error on a fibre line, and the traffic that is actually large is
Docker image pulls, which an apt proxy does not touch. `apt/CLAUDE.md`.

Jobs that are not services publish state through node-exporter's **textfile
collector**, enabled fleet-wide: drop a `.prom` file into
`/var/lib/node_exporter/textfile` and it is scraped with the host's own labels.
`dns/`'s `vpn-domain-sync` is the first user.

When you stand up a service, wire it up in the same change — an unmonitored
service is not finished:

1. Install `prometheus-node-exporter` and enable it (the convention is every
   container exposes :9100).
2. Enrol the host: `ca/scripts/enrol.sh <ip> <name>`, then deploy
   `node-exporter/`. :9100 is TLS everywhere; an un-enrolled host cannot be
   scraped.
3. Add the target to `prometheus/root/etc/prometheus/prometheus.yml` **and** to
   `FLEET` in `ca/scripts/enrol.sh` — the `node` job for host metrics, plus a
   service-specific job if it exports its own. Give it `scheme: https` and the
   `tls_config` block if the service holds a lab certificate.
4. Ship its logs: `infra/ansible/fleet.yml`, and add the host to the
   `alloy` job in `prometheus.yml` alongside its `node` entry.
5. `infra/ansible/monitoring.yml`, then `prometheus/scripts/verify.sh`.
6. Add it to `glpi/services.json`, so GLPI has an appliance for it and alert tickets can name it
   (`glpi/CLAUDE.md`, "Services"); the tests there fail if a Prometheus job has no service.

Prometheus targets are static and hand-maintained, so they rot when a service
moves. They have been wrong before — the `node` job was scraping .50/.51 as
"jellyfin"/"navidrome" long after both moved to .60/.61. If you renumber
anything, grep that file.

## TLS

Every service that speaks HTTP in this lab, except where noted, now serves TLS
off the lab's own CA (`ca/`). Every host in `FLEET` in `ca/scripts/enrol.sh` is
enrolled – the containers, the hermes and metis VMs and lenora. The Home Assistant VM holds a certificate too but is
**not enrolled**: HAOS cannot run step-cli, so it gets one a different way — see
`homeassistant/`.

- **Get a certificate with `ca/scripts/enrol.sh <ip> <name>`.** It installs the
  trust anchors, mints a single-use token on pistis and has the target redeem
  it, so the private key is generated on the host and never moves. Renewal is
  a daily timer authenticated by the certificate itself.
- **Consumers address hosts by name, and certificates carry IP SANs for both
  families.** Addressing by IP began as a necessity — nothing resolved `.home`
  — and the IPv6 rollout is what finally retired it: Prometheus targets,
  Grafana's two datasources and Alloy's push URL are `<name>.home`, verified
  against the DNS SAN the certificates already carried. `enrol.sh` also adds
  each host's ULA as an IP SAN, discovered on the host rather than tabulated.

  A container still resolves **its own** FQDN to `127.0.1.1` (see Container
  defaults), and that turned out to be harmless where it happens — Loki and
  node-exporter bind the wildcard, so they answer on loopback, and TLS verifies
  on the name rather than on whichever address it resolved to. It would bite a
  service bound to one specific non-loopback address.

  One place keeps the IP on purpose: `homelab-tls-renew`, because renewing
  every certificate in the lab should not depend on DNS being up.
- **Per-service TLS config lives in that service's own top-level directory**
  (`forgejo/`, `glpi/`, `grafana/`, `hermes/`, `homeassistant/`, `jellyfin/`,
  `loki/`, `moby/`, `navidrome/`, `prometheus/`), one per container or VM.
  `node-exporter/` and `alloy/` are the exceptions: one service on every host,
  so one directory rather than a copy per host.
- **The Home Assistant VM is the one host that cannot renew itself.** HAOS has
  no step-cli and no openssl, and `/ssl` is read-only to the core container, so
  a timer on lenora drives it over the guest agent. The key is still generated
  in the VM and never leaves it. See `homeassistant/CLAUDE.md`.
- **Deploy order is load-bearing**: `node-exporter/` → `prometheus/` →
  everything else. The exporters go TLS first and Prometheus learns to speak
  TLS second, so there is a window where scrapes fail. Do them together.

- **A service that cannot serve TLS itself gets an nginx in front of it**,
  with the backend rebound to loopback. All three PowerDNS webservers work this
  way. Note that dnsdist *accepts* `certificate`/`key` on its webserver and
  then serves plain HTTP anyway, so "the config validated" is not evidence -
  connect and look.

Encrypted DNS is live on Themis: DoT on :853 and DoH on :443, off the same CA.
Queries over all three transports go through one rule chain, so filtering and
the VPN shunt apply to them identically.

The Proxmox web GUI (lenora:8006) is on the CA too — see `proxmox/CLAUDE.md`.
Only `pveproxy-ssl.*` was replaced; `pve-ssl.*` stays on Proxmox's internal CA
because the cluster API depends on it.

Still plain HTTP, deliberately: the media services. Streaming is LAN-only, so
Jellyfin's :8096 and Navidrome's :4533 are unencrypted, and their metrics
scrapes are plain too – each serves `/metrics` on the same listener as its UI.
Both hosts stay enrolled for node-exporter. See
`jellyfin/CLAUDE.md` and `navidrome/CLAUDE.md`.
