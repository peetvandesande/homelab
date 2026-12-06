#!/usr/bin/env bash
# ARC-seal the mail ruby forwards, such as an alias pointing at another
# provider. From ruby's clone, with sudo:
#
#   sudo ~/homelab/shared/ruby-arc.sh
#
# A forwarded message still carries its original sender, so SPF fails at the
# next hop, and anything that alters it on the way breaks the original DKIM
# signature. The ARC seal records that SPF, DKIM and DMARC passed when the
# mail reached ruby, signed for the domain it was addressed to.
#
# The seal reuses rspamd's DKIM keys and selectors, so it needs no new DNS
# records. This only checks: infra/ansible/outside.yml installs
# /etc/rspamd/local.d/arc.conf. Changes nothing, so safe to re-run.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo"; exit 1; }
ip -4 addr show dev dummy0 2>/dev/null | grep -q "inet 192.168.254.254/" || {
  echo "not ruby: no 192.168.254.254 on dummy0"; exit 1; }
fail=0
ok()  { echo "   $*"; }
bad() { echo "!! $*"; fail=1; }

echo "== postfix"
# Forwarded mail arrives on :25, so rspamd has to see that listener's mail.
milters=$(postconf -h smtpd_milters)
override=$(postconf -hP 'smtp/inet/smtpd_milters' 2>/dev/null || true)
if [[ -n $override ]]; then
  [[ $override == *rspamd* ]] && ok ":25 uses rspamd ($override)" \
    || bad ":25 overrides smtpd_milters without rspamd: $override"
else
  [[ $milters == *rspamd* ]] && ok ":25 uses rspamd ($milters)" \
    || bad "smtpd_milters has no rspamd ('$milters') - ARC cannot seal mail arriving on :25"
fi

echo "== keys"
dump=$(rspamadm configdump dkim_signing 2>/dev/null)
path=$(sed -n 's/^[[:space:]]*path = "\(.*\)";$/\1/p' <<<"$dump" | head -1)
sel=$(sed -n 's/^[[:space:]]*selector = "\(.*\)";$/\1/p' <<<"$dump" | head -1)
[[ $path == *'$domain'* && -n $sel ]] || {
  echo '!! rspamd does not sign from a per-domain ($domain) path - its dkim_signing is:'
  sed 's/^/     /' <<<"$dump"; exit 1; }
ok "DKIM keys: $path, selector $sel"
for k in "${path%/*}"/*.key; do
  [[ -e $k ]] && ok "key for $(basename "${k%.key}")"
done

echo "== rspamd arc"
# The seal has to use the key DKIM signs with, so every setting that chooses
# one must be the same in both: the shared path and selector, and the two maps
# naming the domains whose key has moved to a selector of its own.
arc=$(rspamadm configdump arc 2>/dev/null)
opt() { sed -n "s/^[[:space:]]*$2 = \(.*\);\$/\1/p" <<<"$1" | head -1; }
for o in path selector selector_map path_map use_esld; do
  a=$(opt "$arc" "$o"); d=$(opt "$dump" "$o")
  if [[ $a == "$d" ]]; then ok "arc: $o = ${a:-unset}, as for DKIM"
  else bad "arc has $o = ${a:-unset} where DKIM signing has ${d:-unset} - run infra/ansible/outside.yml for ruby"; fi
done
for o in sign_inbound use_domain_sign_inbound; do
  ok "arc: $o = $(opt "$arc" "$o")"
done
[[ $(opt "$arc" sign_inbound) == true ]] || bad "arc does not seal inbound mail, so nothing forwarded is sealed"

echo "== SRS"
# ARC only helps where the next hop honours ruby's seal. Rewriting the
# envelope sender on forwarded mail makes SPF pass outright.
if systemctl is-active -q postsrsd 2>/dev/null \
   || postconf -h sender_canonical_maps recipient_canonical_maps | grep -qi srs; then
  ok "SRS is in use"
else
  ok "no SRS: forwarded mail keeps its original sender, so SPF fails at the next hop"
fi

echo
[[ $fail -eq 0 ]] && echo "OK - send a test to a forwarding alias and look for ARC-Seal: i=1; ... d=<its domain>" \
  || { echo "FAIL - see !! above"; exit 1; }
