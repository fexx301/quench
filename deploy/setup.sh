#!/usr/bin/env bash
# Prepare an Ubuntu server for Quench (run as root by deploy/push.sh; safe to rerun). Starts nothing.
set -euo pipefail
id quench >/dev/null 2>&1 || useradd --create-home --shell /bin/bash quench
apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -yq curl git rsync build-essential bubblewrap logrotate
install -d -m 750 -o root -g quench /etc/quench
cat >/etc/logrotate.d/quench <<'ROTATE'
/opt/quench/logs/*.log {
    daily
    rotate 7
    compress
    missingok
    notifempty
    copytruncate
}
ROTATE
chown -R quench:quench /opt/quench && install -d -o quench -g quench /opt/quench/logs
sudo -iu quench bash -s <<'USER'
set -euo pipefail
command -v ~/.local/bin/uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
[ -x ~/.cargo/bin/rustup ] || curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain none
[ -x ~/.foundry/bin/cast ] || { curl -sL https://foundry.paradigm.xyz | bash; ~/.foundry/bin/foundryup; }
cd /opt/quench
# the compiler every validator must share, from rust-toolchain.toml
~/.cargo/bin/rustup toolchain install "$(sed -n 's/^channel = "\(.*\)"/\1/p' rust-toolchain.toml)" \
  --profile minimal --target wasm32-unknown-unknown
~/.cargo/bin/cargo build --manifest-path engine/Cargo.toml --release --offline
~/.local/bin/uv venv --python 3.13 --allow-existing .venv
~/.local/bin/uv pip install --python .venv/bin/python -e '.[dev]'
USER
cp /opt/quench/deploy/quench@.service /etc/systemd/system/
while IFS='|' read -r name script args; do
  [[ -z "$name" || "$name" == \#* ]] && continue
  printf 'SCRIPT=%s\nARGS=%s\n' "$script" "$args" > "/etc/quench/$name.env"
done < /opt/quench/deploy/neurons.conf
systemctl daemon-reload
echo "setup done; units installed, none started"
