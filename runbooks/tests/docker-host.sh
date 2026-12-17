#!/usr/bin/env bash
# Exercises the host side for real in a throwaway debian:13 container: the
# runbook_target role as moby, the forced command through sshd, sudoers, and the two
# root programs. systemd is absent, so systemctl is a stub that records its arguments.
# Not part of ci-checks.sh (needs docker and the network). Run from the repo root:
#   runbooks/tests/docker-host.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
name=rb-dev-moby
pub=runbooks/runbook.pub
made_pub=0
cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; ((made_pub)) && rm -f "$pub"; rm -rf "${key:-}"; }
trap cleanup EXIT
key=$(mktemp -d)
ssh-keygen -q -t ed25519 -N '' -f "$key/id" -C test
if [[ ! -e $pub ]]; then cp "$key/id.pub" "$pub"; made_pub=1; fi

docker rm -f "$name" >/dev/null 2>&1 || true
docker run -d --name "$name" debian:13 sleep 3600 >/dev/null
docker exec "$name" sh -c 'apt-get update -qq && apt-get install -y -qq python3 sudo openssh-server needrestart procps >/dev/null 2>&1'
docker exec "$name" sh -c 'printf "#!/bin/sh\necho \"systemctl \$*\" >> /tmp/systemctl.log\ncase \"\$1\" in is-failed) exit 1;; is-active) echo active;; esac\nexit 0\n" > /usr/bin/systemctl; chmod +x /usr/bin/systemctl'

(cd infra/ansible && ansible-playbook fleet.yml --limit moby --tags runbook_target \
  -e ansible_connection=docker -e ansible_host="$name" -e ansible_python_interpreter=/usr/bin/python3 >/dev/null)

inside() { docker exec "$name" sh -c "$1"; }
as_runbook() { # as_runbook <ssh original command>; the forced command as sshd would run it
  docker exec -e "SSH_ORIGINAL_COMMAND=$1" "$name" runuser -u runbook-run -- /usr/local/bin/homelab-runbook
}
fail=0
check() { # check <label> <expected exit> <command...>
  local label=$1 want=$2 got=0; shift 2
  "$@" >/tmp/rb-dev.out 2>&1 || got=$?
  if [[ $got == "$want" ]]; then echo "PASS $label"; else echo "FAIL $label: exit $got, wanted $want"; cat /tmp/rb-dev.out; fail=1; fi
}

echo "-- rendered"
inside 'cat /etc/sudoers.d/homelab-runbook; cat /etc/homelab-runbook/allowed; cat /var/lib/homelab-runbook/.ssh/authorized_keys | cut -c1-120; stat -c "%U %a %n" /var/lib/homelab-runbook/.ssh/authorized_keys /etc/sudoers.d/homelab-runbook; getent passwd runbook-run; passwd -S runbook-run'
inside 'visudo -c' >/dev/null && echo "PASS visudo"

echo "-- forced command, as runbook-run"
check "noop is not allowed on moby" 2 as_runbook noop
check "restart-unit nginx.service" 0 as_runbook "restart-unit nginx.service"
check "sudoers took it: systemctl logged" 0 inside 'grep -q "restart nginx.service" /tmp/systemctl.log'
check "unlisted unit" 2 as_runbook "restart-unit sshd.service"
check "injection" 2 as_runbook "restart-unit nginx.service; id"
check "newline" 2 as_runbook $'restart-unit nginx.service\nid'
check "option" 2 as_runbook "restart-unit --now nginx.service"
check "rerun-job is not allowed on moby" 2 as_runbook "rerun-job nginx.service"
check "free-disk" 0 as_runbook "free-disk"
check "restart-services" 0 as_runbook "restart-services"

echo "-- sudo is narrow"
check "arbitrary systemctl" 1 docker exec "$name" runuser -u runbook-run -- sudo -n /usr/bin/systemctl restart sshd.service
check "no wildcard on the unit" 1 docker exec "$name" runuser -u runbook-run -- sudo -n /usr/bin/systemctl restart nginx.service.evil
check "no shell" 1 docker exec "$name" runuser -u runbook-run -- sudo -n /bin/sh -c id
check "root programs take no arguments" 1 docker exec "$name" runuser -u runbook-run -- sudo -n /usr/local/sbin/homelab-free-disk --x
check "the account cannot edit its key" 2 docker exec "$name" runuser -u runbook-run -- sh -c 'echo x >> /var/lib/homelab-runbook/.ssh/authorized_keys'

echo "-- through sshd (from= pointed at loopback for the test)"
inside 'sed -i "s/from=\"[^\"]*\"/from=\"127.0.0.1\"/" /var/lib/homelab-runbook/.ssh/authorized_keys; mkdir -p /run/sshd; /usr/sbin/sshd'
docker cp "$key/id" "$name:/tmp/id"
inside 'chmod 600 /tmp/id'
ssh_in() { docker exec "$name" ssh -i /tmp/id -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -- runbook-run@127.0.0.1 "$1"; }
check "sshd: allowed command" 0 ssh_in "restart-unit nginx.service"
check "sshd: shell is refused" 2 ssh_in "id"
check "sshd: injection is refused" 2 ssh_in "restart-unit nginx.service; id"
check "sshd: no interactive shell" 2 ssh_in ""

echo "-- root programs"
inside 'mkdir -p /var/cache/apt/archives && dd if=/dev/zero of=/var/cache/apt/archives/junk.deb bs=1M count=5 2>/dev/null; /usr/local/sbin/homelab-free-disk; test ! -e /var/cache/apt/archives/junk.deb' && echo "PASS free-disk clears the apt cache"
inside 'printf "#!/bin/sh\necho NEEDRESTART-VER: 3\necho NEEDRESTART-SVC: nginx.service\necho NEEDRESTART-SVC: dbus.service\necho NEEDRESTART-SVC: runbook-engine.service\necho NEEDRESTART-SVC: networking.service\necho NEEDRESTART-SVC: docker.service\n" > /usr/local/bin/needrestart; chmod +x /usr/local/bin/needrestart; : > /tmp/systemctl.log; /usr/local/sbin/homelab-restart-patched; cat /tmp/systemctl.log'
inside 'grep -q "restart nginx.service" /tmp/systemctl.log && ! grep -Eq "restart (dbus|runbook-engine|networking|docker)" /tmp/systemctl.log' && echo "PASS restart-patched restarts nginx and leaves the never-list alone"

((fail)) && { echo "FAILED"; exit 1; }
echo "all passed"
