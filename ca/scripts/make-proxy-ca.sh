#!/usr/bin/env bash
# Sign a TLS-inspection proxy's CA with the offline G2 root in rootca/.
#
#   ca/scripts/make-proxy-ca.sh shortproxy
#
# The proxy is a stack on moby (moby/CLAUDE.md, "shortproxy"). Its key was
# generated there by the moby role and never leaves; this fetches only the
# signing request, signs it, and writes the certificate into the stack's
# directory in this repo. The certificate then lands by pull request, and the
# merge is what starts the proxy. Nothing here touches moby beyond reading the
# request.
#
# Runs on the workstation and prompts for the root key passphrase, like
# make-intermediate.sh and root-crl.sh - the three scripts that use the root
# key (CLAUDE.md invariant 1). Put the key at rootca/private/root.key from
# Bitwarden, mode 0400, run this, and delete it again.
#
# Refuses to sign twice: pass --force to replace a certificate (a new key on
# moby, or a renewal). The old one stays valid in the root's index until it is
# revoked there and root-crl.sh has run.
set -euo pipefail

cd "$(dirname "$0")/.."
ROOTCA="$PWD/rootca"
MOBY=192.168.8.27
DAYS=1096   # three years: long enough not to be a chore, short enough to be revisited

name=${1:-}
force=0
[[ "${2:-}" == "--force" ]] && force=1
[[ $name =~ ^[a-z]+proxy$ ]] || { echo "usage: $0 <name>proxy [--force]"; exit 1; }

STACK="$PWD/../moby/root/opt/stacks/$name"
CSR="$ROOTCA/csr/$name-ca.csr"
CRT="$STACK/ca/$name-ca.crt"
[[ -d $STACK ]] || { echo "no stack at moby/root/opt/stacks/$name"; exit 1; }

if [[ -f $CRT && $force -eq 0 ]]; then
  echo "== $CRT exists already - nothing to do"
  openssl x509 -in "$CRT" -noout -subject -issuer -dates
  exit 0
fi
[[ -f $ROOTCA/private/root.key ]] \
  || { echo "rootca/private/root.key is missing - put it there from Bitwarden (mode 0400)"; exit 1; }

# The root config was written for /home/peet/ca.g2/root and still says so;
# rewrite `dir` into a throwaway copy, as make-intermediate.sh does.
WORKCNF="$(mktemp -t rootca-cnf.XXXXXX)"
trap 'rm -f "$WORKCNF"' EXIT
sed -e "s|^dir *=.*|dir = $ROOTCA|" "$ROOTCA/openssl.cnf" > "$WORKCNF"

# Over SSH with the host key the repo pins, so the request signed is moby's.
echo "== fetching the signing request from moby"
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile="$PWD/../infra/ansible/known_hosts" \
    "root@$MOBY" "cat /opt/stacks/$name/ca/$name-ca.csr" > "$CSR"
openssl req -in "$CSR" -noout -verify
openssl req -in "$CSR" -noout -subject
openssl req -in "$CSR" -noout -text | grep -q "CN *= *$name\.home " \
  || { echo "the request is not for $name.home - refusing"; exit 1; }

# -policy policy_loose: as for G3, the subject is FR and the root's strict
# policy wants its own GB/England.
echo "== signing with the G2 root (enter the root key passphrase)"
mkdir -p "$STACK/ca"
openssl ca -config "$WORKCNF" \
  -policy policy_loose \
  -extfile "$PWD/proxy-ext.cnf" -extensions v3_proxy_ca \
  -days "$DAYS" -notext -md sha256 -batch \
  -in "$CSR" -out "$CRT"
chmod 644 "$CRT"

echo "== verifying"
openssl verify -CAfile "$ROOTCA/certs/root.crt" "$CRT"
openssl x509 -in "$CRT" -noout -subject -issuer -dates \
  -ext basicConstraints,keyUsage,extendedKeyUsage

echo
echo "== done - delete rootca/private/root.key, then commit rootca/ and"
echo "   moby/root/opt/stacks/$name/ca/$name-ca.crt on a branch: the merge starts the proxy"
