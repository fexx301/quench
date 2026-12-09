#!/usr/bin/env bash
# Move the live subnet from this Mac to the server: wait until both validators are between rounds,
# stop every Quench process here, copy the round logs and validator state (state.json, seed_secret,
# anchors.json, so the seed commitment chain continues), then start every unit on the server.
# Miners republish their axons with the server's address on start (one serve_axon tx per hotkey).
#   deploy/cutover.sh root@<server ip> [ssh key]
set -euo pipefail
HOST=$1; KEY=${2:-$HOME/.ssh/quench_hetzner}
SSH="ssh -i $KEY -o StrictHostKeyChecking=accept-new"
cd "$(dirname "$0")/.."
idle() { tail -1 "logs/$1.log" | grep -qE 'scores \{|weights set|set_weights'; }
until idle validator && idle validator_b; do echo "waiting for both validators to finish their round"; sleep 15; done
pkill -f 'neurons/(validator|miner|adversary|dashboard)\.py' || true
sleep 3
! pgrep -f 'neurons/(validator|miner|adversary|dashboard)\.py' >/dev/null || { echo "processes still running here"; exit 1; }
for d in rounds rounds-b; do rsync -a -e "$SSH" "$d/" "$HOST:/opt/quench/$d/"; done
$SSH "$HOST" 'chown -R quench:quench /opt/quench/rounds /opt/quench/rounds-b && \
  for n in $(grep -v "^#" /opt/quench/deploy/neurons.conf | cut -d"|" -f1); do systemctl enable --now "quench@$n"; done && \
  sleep 20 && systemctl --no-pager --plain list-units "quench@*"'
echo "dashboard: ssh -i $KEY -L 8090:127.0.0.1:8090 $HOST, then open http://localhost:8090"
