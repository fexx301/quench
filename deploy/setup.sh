#!/usr/bin/env bash
# Prepare an Ubuntu server for Quench (run as root by deploy/push.sh; safe to rerun). Starts nothing.
set -euo pipefail
id quench >/dev/null 2>&1 || useradd --create-home --shell /bin/bash quench
# 4 GB of swap: nine processes plus rustc and z3 on a 4 GB server
[ -f /swapfile ] || { fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap -q /swapfile && echo '/swapfile none swap sw 0 0' >> /etc/fstab; }
swapon --show | grep -q /swapfile || swapon /swapfile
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
# swap only under real pressure
echo 'vm.swappiness=10' > /etc/sysctl.d/90-quench.conf && sysctl -q -p /etc/sysctl.d/90-quench.conf
# keys only over SSH; 00- sorts before cloud-init's drop-in, and sshd keeps the first value it reads
printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\n' > /etc/ssh/sshd_config.d/00-quench.conf
sshd -t && systemctl try-reload-or-restart ssh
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
~/.cargo/bin/cargo build --manifest-path prover/Cargo.toml --release --offline
~/.local/bin/uv venv --python 3.13 --allow-existing .venv
~/.local/bin/uv pip install --python .venv/bin/python -e '.[dev]'
USER
cp /opt/quench/deploy/quench@.service /etc/systemd/system/
while IFS='|' read -r name script args; do
  [[ -z "$name" || "$name" == \#* ]] && continue
  printf 'SCRIPT=%s\nARGS=%s\n' "$script" "$args" > "/etc/quench/$name.env"
done < /opt/quench/deploy/neurons.conf
# the validators start rounds on fixed clock slots 1800 s apart (neurons.conf), so no start delay is needed;
# remove the old one (a 7-minute ExecStartPre) where an earlier setup installed it
rm -f /etc/systemd/system/quench@validator_b.service.d/stagger.conf
systemctl daemon-reload
# the compiler runs inside bubblewrap; Ubuntu's AppArmor userns rule must let the quench user use it
sudo -u quench bwrap --ro-bind / / --unshare-all --die-with-parent true && echo "sandbox: bwrap works for the quench user" \
  || echo "sandbox: bwrap FAILED for the quench user (builds would run unsandboxed)"
echo "setup done; units installed, none started"
