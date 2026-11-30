#!/bin/bash
# create_ct.sh - create the LXC container of the new prognoz system on a Proxmox VE host and set it up.
# Run on the Proxmox host as root. Everything is a parameter (environment variable):
#   CTID=110 NAME=prognoz-new STORAGE=local-lvm BRIDGE=vmbr0 IP=dhcp bash create_ct.sh check
#   CTID=110 ... bash create_ct.sh run
# IP: "dhcp" or "192.168.88.130/24" (then also GW=192.168.88.1).
# The forecast code (private repository stokhch/ratan-forecast) comes from one of:
#   FC_SRC=/root/ratan-forecast.tar.gz  - an archive handed over by the developers (no GitHub access needed);
#   GH_TOKEN=...                        - a GitHub token with read access (used for the clone only, not stored).
# Without both only the site is set up.
set -euo pipefail
MODE=${1:-check}
CTID=${CTID:-110}
NAME=${NAME:-prognoz-new}
STORAGE=${STORAGE:-local-lvm}        # container disk
TSTORE=${TSTORE:-local}              # where templates live
BRIDGE=${BRIDGE:-vmbr0}
IP=${IP:-dhcp}
GW=${GW:-}
CORES=${CORES:-2}
MEM=${MEM:-2048}
DISK=${DISK:-16}
DIR=$(cd "$(dirname "$0")" && pwd)

command -v pct >/dev/null || { echo "pct not found: run this on the Proxmox host"; exit 1; }
pveam update >/dev/null 2>&1 || true
TPL=$(pveam available --section system | awk '{print $2}' | grep -E '^ubuntu-24\.04-standard_.*amd64' | sort -V | tail -1)
[ -n "$TPL" ] || { echo "no ubuntu-24.04 template in 'pveam available'"; exit 1; }

echo "container : $CTID ($NAME), $CORES cpu, $MEM MB, ${DISK}G on $STORAGE, net $BRIDGE ip=$IP ${GW:+gw=$GW}"
echo "template  : $TSTORE:vztmpl/$TPL"
if [ -n "${FC_SRC:-}" ]; then [ -f "$FC_SRC" ] || { echo "FC_SRC $FC_SRC not found"; exit 1; }; echo "forecast  : ratan-forecast from $FC_SRC + PostgreSQL"
elif [ -n "${GH_TOKEN:-}" ]; then echo "forecast  : ratan-forecast from GitHub + PostgreSQL"
else echo "forecast  : site only (no FC_SRC or GH_TOKEN)"; fi
if pct status "$CTID" >/dev/null 2>&1; then echo "CTID $CTID already exists: choose another CTID"; exit 1; fi
pvesm status | awk 'NR>1{print "storage   : "$1" "$2" free "int($6/1048576)" GB"}'
[ "$MODE" = run ] || { echo "check only; to create: bash create_ct.sh run"; exit 0; }

pveam list "$TSTORE" | grep -q "$TPL" || pveam download "$TSTORE" "$TPL"
NET="name=eth0,bridge=$BRIDGE,ip=$IP${GW:+,gw=$GW},firewall=1"
pct create "$CTID" "$TSTORE:vztmpl/$TPL" --hostname "$NAME" --unprivileged 1 --features nesting=1 \
  --cores "$CORES" --memory "$MEM" --swap 512 --rootfs "$STORAGE:$DISK" --net0 "$NET" --onboot 1 \
  --description "New prognoz system (prognoz-site + ratan-forecast + PostgreSQL). deploy/proxmox in stokhch/prognoz-site"
pct start "$CTID"
for i in $(seq 1 30); do pct exec "$CTID" -- getent hosts github.com >/dev/null 2>&1 && break; sleep 2; done
pct push "$CTID" "$DIR/setup_ct.sh" /root/setup_ct.sh --perms 700
FC_IN=""
if [ -n "${FC_SRC:-}" ]; then pct push "$CTID" "$FC_SRC" /root/ratan-forecast.tar.gz; FC_IN=/root/ratan-forecast.tar.gz; fi
pct exec "$CTID" -- env GH_TOKEN="${GH_TOKEN:-}" FC_SRC="$FC_IN" bash /root/setup_ct.sh
ADDR=$(pct exec "$CTID" -- hostname -I | awk '{print $1}')
echo "done: site http://$ADDR/   enter: pct enter $CTID"
