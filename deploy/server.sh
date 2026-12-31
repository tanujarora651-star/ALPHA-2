#!/usr/bin/env bash
# Installs ALPHA 2 on a fresh Ubuntu 24.04 server (1 GB of memory is enough).
#   curl -fsSL https://raw.githubusercontent.com/tanujarora651-star/ALPHA-2/main/deploy/server.sh | sudo bash
# Safe to run again: it updates the code and keeps the account, the password and all settings.
# It never asks for, stores or uses an exchange key. The bot trades simulated money only.
set -euo pipefail
export HOME=${HOME:-/root}      # not set when a new server runs this at first boot
main() {
REPO=${ALPHA2_REPO:-https://github.com/tanujarora651-star/ALPHA-2.git} REF=${ALPHA2_REF:-main} SITE=${ALPHA2_SITE:-}
APP=/opt/alpha-2 DATA=/var/lib/alpha2 PY=/opt/alpha-2-venv/bin/python
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a UV_PYTHON_INSTALL_DIR=/opt/uv-python UV_CACHE_DIR=/var/cache/uv
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
[ "$(id -u)" = 0 ] || { echo "Run this as root (put sudo in front of bash)."; exit 1; }
. /etc/os-release; [ "$ID" = ubuntu ] || { echo "This installer is for Ubuntu. This server runs $PRETTY_NAME."; exit 1; }

say "1/6 System packages"
if [ "$(awk '/MemTotal/{print $2}' /proc/meminfo)" -lt 1500000 ] && [ -z "$(swapon --show)" ]; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
apt() { apt-get -qq -o DPkg::Lock::Timeout=300 "$@" >/dev/null; }
apt update; apt install -y git curl ca-certificates gnupg ufw unattended-upgrades
curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
apt update; apt install -y caddy
command -v uv >/dev/null || curl -fsSL https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh >/dev/null 2>&1

say "2/6 ALPHA 2"
id alpha2 >/dev/null 2>&1 || useradd --system --home-dir $DATA --shell /usr/sbin/nologin alpha2
install -d -o alpha2 -g alpha2 -m 700 $DATA /var/backups/alpha2
if [ -d $APP/.git ]; then git -C $APP fetch -q origin "$REF"; else git clone -q --no-checkout "$REPO" $APP; git -C $APP fetch -q origin "$REF"; fi
git -C $APP checkout -q --force --detach FETCH_HEAD
uv venv -q --allow-existing --python 3.13 /opt/alpha-2-venv
uv pip install -q --python $PY -r $APP/backend/requirements.txt

say "3/6 Background service, daily backup, commands"
cat > /etc/systemd/system/alpha2.service <<U
[Unit]
Description=ALPHA 2 paper-trading bot
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0
[Service]
User=alpha2
WorkingDirectory=$APP/backend
Environment=ALPHA2_EXIT_ON_FAULT=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
ExecStart=$PY -m alpha2 --data $DATA --host 127.0.0.1 --port 8420
Restart=always
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
CapabilityBoundingSet=
ReadWritePaths=$DATA
[Install]
WantedBy=multi-user.target
U
cat > /etc/systemd/system/alpha2-backup.service <<U
[Unit]
Description=Copy the ALPHA 2 account
[Service]
Type=oneshot
User=alpha2
ExecStart=$PY $APP/deploy/backup.py $DATA/live /var/backups/alpha2 14
U
cat > /etc/systemd/system/alpha2-backup.timer <<U
[Unit]
Description=Daily copy of the ALPHA 2 account
[Timer]
OnCalendar=*-*-* 00:20:00 UTC
Persistent=true
[Install]
WantedBy=timers.target
U
cat > /usr/local/bin/alpha2-password <<U
#!/bin/sh
# Shows the address, makes a new app password, shows it once and signs every device out.
[ ! -s $DATA/address ] || echo "Address:  https://\$(cat $DATA/address)"
echo "New password on the next line:"
cd $APP/backend && exec sudo -u alpha2 PYTHONDONTWRITEBYTECODE=1 $PY -m alpha2 --data $DATA --new-password
U
cat > /usr/local/bin/alpha2-update <<U
#!/bin/sh
# Installs the newest version from GitHub. The account and password stay. Works for a private repository after alpha2-private.
set -e
git -C $APP fetch -q origin main
git -C $APP show FETCH_HEAD:deploy/server.sh > /run/alpha2-server.sh
exec bash /run/alpha2-server.sh
U
cat > /usr/local/bin/alpha2-private <<'U'
#!/bin/sh
# Gives this server its own read-only key, so updates keep working when the GitHub repository is private.
set -e
APP=/opt/alpha-2 KEY=/root/.ssh/alpha2_deploy
REPO=${ALPHA2_SSH_REPO:-git@github.com:tanujarora651-star/ALPHA-2.git}
mkdir -p -m 700 /root/.ssh
[ -f $KEY ] || ssh-keygen -q -t ed25519 -N "" -C "alpha2-server" -f $KEY
export GIT_SSH_COMMAND="ssh -i $KEY -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
if git ls-remote -q "$REPO" HEAD >/dev/null 2>&1; then
  git -C $APP remote set-url origin "$REPO"; git -C $APP config core.sshCommand "$GIT_SSH_COMMAND"
  echo "Connected. You can make the repository private now. Updates keep working."
else
  echo "1. Open https://github.com/tanujarora651-star/ALPHA-2/settings/keys/new"
  echo "2. Title: ALPHA 2 server. Leave 'Allow write access' off. Paste this key:"; echo; cat $KEY.pub; echo
  echo "3. Press 'Add key', then run alpha2-private again."
fi
U
chmod 755 /usr/local/bin/alpha2-password /usr/local/bin/alpha2-update /usr/local/bin/alpha2-private

NEW=""
[ -f $DATA/live/alpha2.db ] || NEW=$(alpha2-password | tail -n 1)
systemctl daemon-reload; systemctl enable -q alpha2 alpha2-backup.timer; systemctl restart alpha2; systemctl start alpha2-backup.timer

say "4/6 Firewall"
ufw allow OpenSSH >/dev/null; ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; ufw --force enable >/dev/null

say "5/6 Secure address"
IP=$(curl -4fsS --max-time 10 https://api.ipify.org || curl -4fsS --max-time 10 https://checkip.amazonaws.com); IP=$(echo "$IP" | tr -d '[:space:]')
site() {   # $1 address, $2 certificate settings
  cat > /etc/caddy/Caddyfile <<C
{
	default_sni $1
}
https://$1 {
	$2
	encode gzip
	header X-Robots-Tag noindex
	header Strict-Transport-Security max-age=31536000
	reverse_proxy 127.0.0.1:8420
}
C
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 || return 1
  systemctl restart caddy
  for _ in $(seq "${3:-30}"); do curl -fsS --max-time 5 ${ALPHA2_TEST_TLS:+-k} "https://$1/api/health" >/dev/null 2>&1 && { URL="https://$1"; return 0; }; sleep 3; done
  return 1
}
URL="" OLD=$(cat $DATA/address 2>/dev/null || true)
SHORT="tls {
		issuer acme {
			profile shortlived
		}
	}"
if [ -n "$SITE" ]; then site "$SITE" "${ALPHA2_TEST_TLS:+tls internal}" || true
elif [ -n "$OLD" ] && [ "$OLD" != "$IP" ]; then site "$OLD" "" || true
else site "$IP" "$SHORT" || site "$(echo "$IP" | tr . -).sslip.io" "" 40 || true; fi        # some networks refuse one of the two
[ -z "$URL" ] || echo "${URL#https://}" > $DATA/address

say "6/6 Waiting for live prices"
for _ in $(seq 60); do H=$(curl -fsS --max-time 5 http://127.0.0.1:8420/api/health 2>/dev/null || true); echo "$H" | grep -q '"stage":"scanning"' && break; sleep 3; done
FUT=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 https://fapi.binance.com/fapi/v1/time || true)
echo; echo "=================================================="
if echo "$H" | grep -q '"stage":"scanning"'; then echo " ALPHA 2 is running and reading live prices."; else echo " ALPHA 2 is installed but has no live prices yet."; echo " Details: journalctl -u alpha2 -n 30"; fi
if [ "$FUT" = 200 ]; then echo " Prices: Binance futures"; else echo " Prices: Binance spot. Futures refuse this server's location (code $FUT)."; fi
if [ -n "$URL" ]; then echo; echo " Open on your phone:  $URL"; else echo; echo " No secure address yet. Run this installer again in 10 minutes."; fi
if [ -n "$NEW" ]; then echo " Password:            $NEW"; echo; echo " Save the password now. It is not shown again."; else echo " Password: unchanged. For a new one, run: alpha2-password"; fi
echo "=================================================="
echo "$H" | grep -q '"stage":"scanning"' && [ -n "$URL" ]
}
main "$@"
