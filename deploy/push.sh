#!/usr/bin/env bash
# Copy Quench to a fresh Ubuntu server, prepare it and run the acceptance checks. Starts nothing.
#   deploy/push.sh root@<server ip> [ssh key, default ~/.ssh/quench_hetzner]
# Copies the repo with its git history (records name the commit), hotkeys and coldkeypub files only
# (never a coldkey), the LLM key file, and the validator's test EVM key for anchoring. Secrets go
# file to file over ssh and are never printed. Rerun after new commits to update the code.
set -euo pipefail
HOST=$1; KEY=${2:-$HOME/.ssh/quench_hetzner}
SSH="ssh -i $KEY -o StrictHostKeyChecking=accept-new"
cd "$(dirname "$0")/.."

$SSH "$HOST" 'install -d /opt/quench'
rsync -az --delete -e "$SSH" --exclude .venv --exclude .cache --exclude logs --exclude rounds --exclude rounds-b \
  --exclude recordings --exclude __pycache__ --exclude 'engine/target' --exclude 'prover/target' --exclude 'contracts/out' --exclude 'contracts/cache' ./ "$HOST:/opt/quench/"
# recordings only ever grow: the live translator records replies on the server that this copy lacks
# The production spend database and active request locks belong to this host.
rsync -az -e "$SSH" --exclude '*.sqlite*' --exclude '*.tmp' recordings/ "$HOST:/opt/quench/recordings/"
$SSH "$HOST" 'bash /opt/quench/deploy/setup.sh'
$SSH "$HOST" 'install -d -m 700 -o quench -g quench /home/quench/.bittensor /home/quench/.bittensor/wallets /home/quench/.bittensor/quench-evm'

W=$HOME/.bittensor/wallets
for w in quench quench-ops; do  # macOS rsync has no --chmod: tar exactly these two paths, permissions set there
  COPYFILE_DISABLE=1 tar -C "$W/$w" -cf - coldkeypub.txt hotkeys | \
    $SSH "$HOST" "umask 077 && install -d -m 700 /home/quench/.bittensor/wallets/$w && tar -C /home/quench/.bittensor/wallets/$w -xf -"
done
$SSH "$HOST" 'for w in quench quench-ops; do test ! -e /home/quench/.bittensor/wallets/$w/coldkey || { echo "a coldkey reached the server: $w"; exit 1; }; done'

tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
python3 -c 'import json,sys; k=json.load(open(sys.argv[1])); json.dump({"validator": k["validator"]}, open(sys.argv[2], "w"))' \
  "$HOME/.bittensor/quench-evm/keys.json" "$tmp"   # the anchoring key only, not the escrow test keys
$SSH "$HOST" 'umask 077 && cat > /home/quench/.bittensor/quench-evm/keys.json' < "$tmp"
$SSH "$HOST" 'umask 027 && cat > /etc/quench/llm.env' < "$HOME/.config/quench/llm.env"
$SSH "$HOST" 'chown root:quench /etc/quench/llm.env && chown -R quench:quench /home/quench/.bittensor && chmod 700 /home/quench/.bittensor'

# acceptance: the suite, and the same scoring bytes as the committed macOS run
$SSH "$HOST" "sudo -iu quench bash -c 'cd /opt/quench && .venv/bin/python -m pytest -q | tail -1 && \
  .venv/bin/python scripts/determinism.py 8 > /tmp/det.txt && diff <(cut -c1-60 docs/determinism.txt) <(cut -c1-60 /tmp/det.txt) \
  && echo determinism: same bytes as macOS'"
echo "pushed; start with deploy/cutover.sh $HOST"
