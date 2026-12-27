#!/usr/bin/env bash
# fail is set by verify-lib.sh, sourced below.
# shellcheck disable=SC2154
cd "$(dirname "$0")/.." || exit 1
# shellcheck disable=SC1091
source ../ca/scripts/verify-lib.sh
# shellcheck disable=SC1091
source ../infra/versions.env
HOST=192.168.8.59
on() { ssh -o BatchMode=yes "root@$HOST" "$@" 2>/dev/null; }

echo "== runner"
[[ $(on systemctl is-active forgejo-runner) == active ]] && pass "forgejo-runner is active" \
  || bad "forgejo-runner is active" "$(on systemctl is-active forgejo-runner)"
renewal_ok talos "$HOST"

echo "== pinned tools"
check() { [[ $2 == "$3" ]] && pass "$1 $2" || bad "$1 $2" "$3"; }
check tofu "$TOFU_VERSION" "$(on tofu version | sed -n 's/^OpenTofu v//p' | head -1)"
check gitleaks "$GITLEAKS_VERSION" "$(on gitleaks version)"
check ansible-core "$ANSIBLE_CORE_VERSION" "$(on ansible --version | sed -n 's/^ansible \[core \(.*\)\]$/\1/p')"

echo "== what a job can reach: only the GitHub and minting keys"
keys=$(on 'ls /var/lib/forgejo-runner/.ssh | tr "\n" " "')
[[ $keys == "config github github.pub known_hosts pistis-mint pistis-mint.pub " ]] && pass "the account holds only the GitHub and minting keys" \
  || bad "the account holds only the GitHub and minting keys" "$keys"
groups=$(on id -Gn forgejo-runner)
[[ $groups == forgejo-runner ]] && pass "no group beyond its own" || bad "no group beyond its own" "$groups"
on 'test ! -e /etc/sudoers.d/forgejo-runner && ! command -v bws >/dev/null' \
  && pass "no sudo rule, no Bitwarden client" || bad "no sudo rule, no Bitwarden client" "found"

echo "== the sandbox a commit under review is checked in"
box() { on "runuser -u forgejo-runner -- env -i bwrap --unshare-all --die-with-parent --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 --proc /proc --dev /dev --tmpfs /tmp /bin/sh -c '$1'" 2>/dev/null; }
on 'test -x /usr/local/bin/homelab-sandbox-checks && command -v bwrap >/dev/null' \
  && pass "bubblewrap and the sandbox checks are installed" || bad "bubblewrap and the sandbox checks are installed" "missing: ci.yml --limit talos"
[[ $(box 'echo in') == in ]] && pass "the runner's account can start a sandbox" || bad "the runner's account can start a sandbox" "bwrap would not start"
[[ $(box 'grep -c -v -E "^ *lo:|Inter-|face" /proc/net/dev') == 0 ]] \
  && pass "it has no network but its own loopback" || bad "it has no network but its own loopback" "$(box 'cat /proc/net/dev' | tail -n +3 | cut -d: -f1 | tr -d ' ' | tr '\n' ' ')"
[[ $(box 'ls /var/lib/forgejo-runner /etc/forgejo-runner 2>/dev/null | wc -l') == 0 ]] \
  && pass "it sees none of the runner's keys or secrets" || bad "it sees none of the runner's keys or secrets" "something is visible"
[[ -z $(box 'env | grep -i -E "token|secret|key" || true') ]] && pass "its environment holds no token" || bad "its environment holds no token" "found one"

echo; (( fail )) && echo "$fail check(s) failed" || echo "all checks passed"; exit $fail
