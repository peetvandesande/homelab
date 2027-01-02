#!/usr/bin/env bash
# Applies one merge to main: runs only the playbooks whose sources changed, in the
# order the services depend on each other. Called by CI after the checks pass.
#
#   apply.sh <old-commit> <new-commit>            apply
#   apply.sh --plan <old-commit> <new-commit>     print what would run, touch nothing
#
# Does nothing until a person has run infra/ansible/deploy-access.yml, which is what
# gives talos a key and the secrets. Hosts holding the keys to everything else stay
# out of reach of this: pistis (the CA), lenora (the hypervisor), talos and lexie
# (the runners and the responder), and ruby and jennie. A change to those is printed
# for a person to apply.
#
# The whole merge is one entry in the action log, apply:merge, written before anything
# runs and again at the end with what is left for a person, as "person: ci:lexie
# outside:ruby,jennie hand:router": the playbook and the hosts it has to be run for, or
# "hand" and the area for what no playbook applies. change-merge on lexie reads it to
# close the merge's change in GLPI, or to say what the change still waits for
# (servicedesk/CLAUDE.md, "Closing on evidence").
#
# Certificates are the exception that proves it: enrol.yml re-issues a reachable
# host whose names differ from FLEET, through talos's key on pistis, which only
# allows the names a person approved there with ca.yml.
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1

plan=0
[[ ${1:-} == --plan ]] && { plan=1; shift; }
old=${1:-}; new=${2:-}
DEPLOY=/etc/forgejo-runner/deploy
log=$PWD/infra/scripts/action-log
# Baseline hosts the runner never reaches. hermes is off unless a lab is running.
LIMIT='!pistis:!lenora:!talos:!lexie:!hermes'

if [[ -z $old || -z $new ]] || ! git rev-parse -q --verify "$old^{commit}" >/dev/null \
   || [[ $old =~ ^0+$ ]]; then
  echo "no previous commit to compare with; nothing to apply"
  exit 0
fi
mapfile -t changed < <(git diff --name-only "$old" "$new")

matches() { printf '%s\n' "${changed[@]}" | grep -qE "$1"; }
roles() { printf '^infra/ansible/roles/(%s)/' "$1"; }

need=()
matches "^ca/scripts/enrol\.sh$|$(roles 'enrol')|^infra/ansible/enrol\.yml" && need+=(enrol)
# A FLEET change can be a new host, which needs the baseline as well as a certificate.
matches "^ca/scripts/enrol\.sh$|^(alloy/root|apt/|fleet/|glpi-agent/root/|node-exporter/|shared/sshkeys\.pub$)|^runbooks/(root/etc/runbook/rules\.toml|runbook\.pub|root/usr/local/(bin/homelab-runbook|sbin/homelab-))|^infra/ansible/filter_plugins/(runbook_rules|install_files)\.py|$(roles 'node_exporter|hygiene|admin_keys|apt_security|alloy|glpi_agent|runbook_target|responder_target|install_files')|^responder/responder\.pub$|^infra/ansible/fleet\.yml|^infra/scripts/action-log$" && need+=(fleet)
# DNS before monitoring: a new host's name must exist before Prometheus first
# asks for it, or Themis caches the NXDOMAIN for the zone's negative TTL, an hour.
matches "^dns/(pythia|delphi|themis|ansible)/|$(roles 'dns_stack')|^infra/ansible/dns\.yml" && need+=(dns)
matches "^(prometheus|loki|grafana)/root/|$(roles 'prometheus|loki|grafana')|^infra/ansible/monitoring\.yml" && need+=(monitoring)
# glpi/services.json is the list the glpi role turns into appliances, so a change to it needs the role.
matches "^(jellyfin|navidrome|moby|glpi|forgejo)/root/|^glpi/services\.json$|$(roles 'jellyfin|navidrome|moby|glpi|forgejo')|^infra/ansible/apps\.yml" && need+=(apps)
matches "^metis/root/|$(roles 'metis')" && need+=(metis)

person=$(printf '%s\n' "${changed[@]}" | grep -E \
  "^(apt|ca|cal|responder|runbooks|servicedesk|offsite|forgejo-runner|talos|outside|estate-report|github-alerts|web-visits|wordpress|roundcube|postfixadmin|wireguard|router|wan-watchdog|wifi-watchdog|appletv-uk|proxmox|shared|hermes|daedalus)/|^(forgejo|moby|glpi)/ruby/|^alloy/outside/|^(router-metrics|homeassistant|sally)/|^glpi-agent/root/|$(roles 'glpi_agent|step_ca|responder|responder_target|runbook|servicedesk|offsite|estate_report|github_alerts|web_visits|forgejo_runner|talos|outside_host|install_files|lenora|hermes|apt_security')|^glpi/services\.json$|^infra/ansible/filter_plugins/install_files\.py|^infra/ansible/(ca|ci|offsite|outside|platform|sally|deploy-access)\.yml" \
  | grep -vx 'ca/scripts/enrol\.sh' | grep -vE '\.md$|(^|/)tests/' || true)

# Who applies what the runner does not reach: a pattern, a tab, then the playbook and
# the hosts a person runs it for. The first row that matches a path decides it. A path
# no row matches is "hand" and its top directory: no playbook run settles it, and the
# change it belongs to waits for a person to close it.
person_rows=(
  $'^responder/responder\\.pub$|roles/responder_target/\tfleet:pistis,lenora,talos,lexie'
  $'^(responder|servicedesk|estate-report|github-alerts|web-visits)/|roles/(responder|servicedesk|estate_report|github_alerts|web_visits)/|^glpi/services\\.json$\tci:lexie'
  $'^runbooks/|roles/runbook/\tci:lexie fleet:lexie'
  $'^forgejo-runner/|roles/forgejo_runner/|^infra/ansible/ci\\.yml$\tci:lexie,talos'
  $'^talos/|roles/talos/\tci:talos'
  $'^ca/|roles/step_ca/|^infra/ansible/ca\\.yml$\tca:pistis'
  $'^(outside|wireguard)/|^alloy/outside/|roles/outside_host/|^infra/ansible/outside\\.yml$\toutside:jennie,ruby'
  $'^(cal|wordpress|roundcube|postfixadmin)/|^(forgejo|moby|glpi)/ruby/\toutside:ruby'
  $'^apt/|roles/apt_security/\tfleet:pistis,lenora,talos,lexie outside:jennie,ruby'
  $'^offsite/|roles/offsite/|^infra/ansible/offsite\\.yml$\toffsite:lexie,moby,forgejo,glpi outside:ruby'
  $'^proxmox/|roles/lenora/|^infra/ansible/platform\\.yml$\tplatform:lenora'
  $'^hermes/|roles/hermes/\tplatform:hermes'
  $'^sally/|^infra/ansible/sally\\.yml$\tsally:sally'
  # The GLPI agent: the runner's fleet run covers the fleet, and sally, ruby and jennie get
  # the same role from a person. sally's own timer window reaches sally alone.
  $'^glpi-agent/root/etc/systemd/system/homelab-glpi-agent\\.timer\\.d/sally\\.conf$\tsally:sally'
  $'^glpi-agent/|roles/glpi_agent/\toutside:jennie,ruby sally:sally'
)
person_runs=()
while IFS= read -r path; do
  [[ -n $path ]] || continue
  found=hand:${path%%/*}
  for row in "${person_rows[@]}"; do
    if [[ $path =~ ${row%%$'\t'*} ]]; then found=${row#*$'\t'}; break; fi
  done
  read -ra parts <<<"$found"
  person_runs+=("${parts[@]}")
done <<<"$person"
if ((${#person_runs[@]})); then
  mapfile -t person_runs < <(printf '%s\n' "${person_runs[@]}" | sort -u)
fi
if [[ -n $person ]]; then
  echo "== needs a person: these do not reach their hosts through CI"
  printf '%s\n' "$person" | sed 's/^/   /'
  echo "== for a person to apply: ${person_runs[*]}"
fi

# The merge as a whole, in the action log: nothing is applied unless it can be recorded
# first, and however this ends the entry says so, with what is left for a person.
whole='' outcome=''
finish() {
  [[ -n $whole ]] || return 0
  "$log" end "$whole" --action apply:merge "${outcome:-$([[ $1 == 0 ]] && echo succeeded || echo failed)}" \
    --detail "person: ${person_runs[*]:-none}"
}
if ((!plan)); then
  whole=$("$log" start --action apply:merge --targets "${need[*]:-none}") \
    || { echo "== cannot write the action log; refusing to apply"; exit 1; }
  trap 'finish $?' EXIT
fi

if ((${#need[@]} == 0)); then
  echo "== no playbook to run"
  exit 0
fi
echo "== to apply: ${need[*]}"
((plan)) && exit 0

if [[ ! -r $DEPLOY/key ]]; then
  echo "== apply is not enabled on this runner (see infra/ansible/deploy-access.yml); skipping"
  outcome=refused
  exit 0
fi
export ANSIBLE_PRIVATE_KEY_FILE=$DEPLOY/key HOMELAB_PRIVATE=$DEPLOY/private
export HOMELAB_DNS_SECRETS=$DEPLOY/private/dns/secrets.env
# Tells a role it runs from here, so it skips what only a person's run can reach.
export HOMELAB_APPLY_ON_MERGE=1
export PATH=/opt/ci/bin:$PATH
cd infra/ansible || exit 1

# run <name> <targets> <ansible-playbook arguments>. Nothing is applied unless the
# action can be recorded first.
run() {
  local name=playbook:$1 targets=$2 id
  shift 2
  echo "== ansible-playbook $*"
  id=$("$log" start --action "$name" --targets "$targets") \
    || { echo "== cannot write the action log; refusing to apply"; exit 1; }
  if ansible-playbook "$@"; then
    "$log" end "$id" --action "$name" succeeded || exit 1
  else
    "$log" end "$id" --action "$name" failed
    exit 1
  fi
}
for item in "${need[@]}"; do
  case $item in
    # pistis-mint is talos's forced-command key: the arguments are the request.
    enrol) run enrol "$LIMIT" enrol.yml --limit "$LIMIT" -e '{"enrol_minter": ["ssh", "pistis-mint"]}' ;;
    fleet) run fleet "$LIMIT" fleet.yml --limit "$LIMIT" ;;
    monitoring) run monitoring prometheus,loki,grafana monitoring.yml ;;
    dns) run dns pythia,delphi,themis dns.yml ;;
    apps) run apps jellyfin,navidrome,moby,glpi,forgejo apps.yml ;;
    metis) run metis metis platform.yml --limit metis ;;
  esac
done
echo "== applied"
