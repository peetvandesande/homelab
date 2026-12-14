#!/usr/bin/env bash
# Keeps BIND's docker.local zone in step with ruby's running containers. Managed
# in homelab/outside; installed by infra/ansible/outside.yml. A container without
# exactly one address, such as one that has already gone, is skipped.
set -Eeuo pipefail

ZONE="docker.local"
DNS_SERVER="127.0.0.1"
# Docker answers "invalid IP" for a container with no address, and two networks'
# addresses run together. Neither can go in a record.
IPV4='^[0-9]{1,3}(\.[0-9]{1,3}){3}$'

echo "Starting Docker-to-BIND Live Synchronization..."

update_dns() {
    local action=$1
    local name=$2
    local ip=$3

    if [[ "$action" == "add" ]]; then
        echo "Registering: ${name}.${ZONE} -> ${ip}"
        nsupdate <<NSUPDATE_EOF
server ${DNS_SERVER}
zone ${ZONE}
update delete ${name}.${ZONE}. A
update add ${name}.${ZONE}. 60 A ${ip}
send
NSUPDATE_EOF
    elif [[ "$action" == "delete" ]]; then
        echo "De-registering: ${name}.${ZONE}"
        nsupdate <<NSUPDATE_EOF
server ${DNS_SERVER}
zone ${ZONE}
update delete ${name}.${ZONE}. A
send
NSUPDATE_EOF
    fi
}

echo "Syncing active containers..."
docker ps --format '{{.Names}}' | while read -r name; do
    ip=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$name" | head -n1) || true
    if [[ "$ip" =~ $IPV4 ]]; then
        update_dns "add" "$name" "$ip"
    fi
done

# Listen to the Docker stream using robust JSON strings and jq
docker events --filter "type=container" --filter "event=start" --filter "event=die" --format '{{json .}}' | while read -r line; do
    action=$(echo "$line" | jq -r '.Action')
    name=$(echo "$line" | jq -r '.Actor.Attributes.name')
    id=$(echo "$line" | jq -r '.Actor.ID')

    if [[ "$action" == "start" ]]; then
        ip=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$id" | head -n1) || true
        if [[ "$ip" =~ $IPV4 ]]; then
            update_dns "add" "$name" "$ip"
        fi
    elif [[ "$action" == "die" ]]; then
        update_dns "delete" "$name" ""
    fi
done
