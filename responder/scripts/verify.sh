#!/usr/bin/env bash
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
source ../ca/scripts/verify-lib.sh
# shellcheck disable=SC1091
source ../../homelab-private/responder/secrets.env
HOST=192.168.8.24
R="ssh -o BatchMode=yes root@$HOST"
fail=${fail:-0}

echo "== service"
[[ $($R 'systemctl is-active responder') == active ]] && pass "responder active" || bad "responder active" "not active"

echo "== webhook"
code() { curl -sS --cacert "$CA_ROOT" -o /dev/null -w '%{http_code}' --max-time 5 "$@" 2>/dev/null; }
URL="https://$HOST:9095/alert"
c=$(code -X POST -d '{}' "$URL"); [[ $c == 401 ]] && pass "no token is refused (401)" || bad "no token is refused" "$c"
c=$(code -X POST -H "Authorization: Bearer $RESPONDER_TOKEN" -d '{"alerts":[{"status":"firing","labels":{"alertname":"verify-not-allowlisted"}}]}' "$URL")
[[ $c == 202 ]] && pass "valid token accepted, unlisted alert ignored (202)" || bad "valid token accepted" "$c"

echo "== account"
$R 'runuser -u responder -- cat /home/peet/.bash_history' >/dev/null 2>&1 \
  && bad "responder cannot read /home/peet" "it can" || pass "responder cannot read /home/peet"
$R 'runuser -u responder -- sudo -n true' >/dev/null 2>&1 \
  && bad "responder has no sudo" "it has" || pass "responder has no sudo"
$R 'runuser -u responder -- curl -fsS --max-time 8 -o /dev/null https://prometheus.home:9090/-/healthy' \
  && pass "responder reaches Prometheus over verified TLS" || bad "responder reaches Prometheus" "failed"
[[ $($R 'stat -c "%U:%G %a" /etc/responder/api.env') == "root:root 600" ]] \
  && pass "the API key file is root-only (root:root 600)" || bad "the API key file is root-only" "check /etc/responder/api.env"
$R 'runuser -u responder -- cat /etc/responder/api.env' >/dev/null 2>&1 \
  && bad "responder cannot read the API key file" "it can" || pass "responder cannot read the API key file"
$R 'systemctl show responder -p EnvironmentFiles' | grep -q api.env \
  && pass "responder.service loads the key" || bad "responder.service loads the key" "no EnvironmentFile"
$R 'systemctl show responder -p ReadOnlyPaths' | grep -q '/var/lib/responder/.ssh' \
  && pass "the service cannot write its own ssh settings" || bad "the service cannot write its own ssh settings" "no ReadOnlyPaths for .ssh"
$R 'grep -qx lexie /etc/responder/hosts' \
  && bad "lab's host list leaves out lexie" "lexie is listed" || pass "lab's host list leaves out lexie"
$R 'runuser -u responder -- lab ssh lexie uptime' 2>&1 | grep -q "does not reach lexie" \
  && pass "lab refuses lexie" || bad "lab refuses lexie" "not refused"
$R 'runuser -u responder -- lab ssh -oProxyCommand=id prometheus uptime' >/dev/null 2>&1 \
  && bad "lab refuses an option as a host" "it ran" || pass "lab refuses an option as a host"
$R 'runuser -u responder -- lab prom up' 2>&1 | grep -q '^up{' \
  && pass "lab reaches Prometheus over verified TLS" || bad "lab reaches Prometheus" "no result"
# Every host on lab's list: an account there that takes lexie's key, and a pinned host key here.
for h in $($R 'cat /etc/responder/hosts' </dev/null); do
  [[ $h == hermes ]] && continue   # off unless a lab is running
  $R "runuser -u responder -- lab ssh $h true" </dev/null >/dev/null 2>&1 \
    && pass "the responder can look at $h" || bad "the responder can look at $h" "no account there (fleet.yml for it), or no pinned key here (ci.yml)"
done
$R 'grep -q "^responder_consecutive_failures " /var/lib/node_exporter/textfile/responder.prom' \
  && pass "responder metrics are published" || bad "responder metrics are published" "no responder.prom"

(( fail )) && { echo "== $fail failure(s)"; exit 1; } || echo "== ok"
