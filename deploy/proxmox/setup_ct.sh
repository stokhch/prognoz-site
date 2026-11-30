#!/bin/bash
# setup_ct.sh - inside the container (Ubuntu 24.04): nginx with prognoz-site, update timer,
# and, with FC_SRC (archive of ratan-forecast) or GH_TOKEN, ratan-forecast in a venv + PostgreSQL 16 with the forecast schema.
# Idempotent: can be run again (bash /root/setup_ct.sh) to repair or update.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
SITE_REPO=https://github.com/stokhch/prognoz-site.git
FC_REPO=github.com/stokhch/ratan-forecast.git

apt-get update -q
apt-get install -y -q nginx git rsync python3 python3-venv ca-certificates unattended-upgrades >/dev/null   # security updates of Ubuntu daily

# --- site: git checkout in /srv/prognoz-site/repo, built copy in /srv/prognoz-site/www ---
install -d /srv/prognoz-site
[ -d /srv/prognoz-site/repo/.git ] || git clone -q "$SITE_REPO" /srv/prognoz-site/repo
cat > /usr/local/bin/prognoz-site-update <<'SH'
#!/bin/bash
# Pull prognoz-site and publish it like the GitHub Pages workflow (RSS feed + cache busting).
set -euo pipefail
cd /srv/prognoz-site/repo
git fetch -q origin main && git reset -q --hard origin/main
V=$(git rev-parse --short HEAD)
[ "$(cat /srv/prognoz-site/version 2>/dev/null)" = "$V" ] && [ "${1:-}" != force ] && exit 0
B=/srv/prognoz-site/build-$V
rm -rf "$B"; rsync -a --exclude .git ./ "$B/"
python3 "$B/tools/make_feed.py" >/dev/null && python3 "$B/tools/stamp_version.py" "$V" >/dev/null
ln -sfn "$B" /srv/prognoz-site/www.new && mv -T /srv/prognoz-site/www.new /srv/prognoz-site/www
echo "$V" > /srv/prognoz-site/version
for d in /srv/prognoz-site/build-*; do [ "$d" = "$B" ] || rm -rf "$d"; done
echo "prognoz-site $V published"
SH
chmod 755 /usr/local/bin/prognoz-site-update
/usr/local/bin/prognoz-site-update force

cat > /etc/nginx/sites-available/prognoz <<'NG'
server {
    listen 80 default_server;
    server_name _;
    root /srv/prognoz-site/www;
    index index.html;
    charset utf-8;
    gzip on;
    gzip_types text/css application/javascript application/json image/svg+xml application/xml text/xml;
    location / { try_files $uri $uri/ =404; }
    location ~* \.(js|css|woff2|svg|png|jpg)$ { expires 7d; }
    location /data/ { expires 10m; add_header Access-Control-Allow-Origin *; }
    location ~ /\. { deny all; }
    error_page 404 /404.html;
}
NG
ln -sfn /etc/nginx/sites-available/prognoz /etc/nginx/sites-enabled/prognoz
rm -f /etc/nginx/sites-enabled/default
nginx -t -q && systemctl reload nginx

cat > /etc/systemd/system/prognoz-site-update.service <<'U'
[Unit]
Description=Pull and publish prognoz-site
[Service]
Type=oneshot
ExecStart=/usr/local/bin/prognoz-site-update
U
cat > /etc/systemd/system/prognoz-site-update.timer <<'U'
[Unit]
Description=Update prognoz-site every 15 minutes
[Timer]
OnBootSec=2min
OnUnitActiveSec=15min
[Install]
WantedBy=timers.target
U
systemctl daemon-reload && systemctl enable -q --now prognoz-site-update.timer

# --- forecast code + PostgreSQL (with FC_SRC or GH_TOKEN; again on re-runs once installed) ---
if [ -n "${FC_SRC:-}" ] || [ -n "${GH_TOKEN:-}" ] || [ -d /opt/ratan-forecast ]; then
  apt-get install -y -q postgresql postgresql-client >/dev/null
  if [ -n "${FC_SRC:-}" ]; then
    # archive made by make_bundle.sh: top folder ratan-forecast/; replaces the code, keeps .venv
    install -d /opt/ratan-forecast
    tar -xzf "$FC_SRC" -C /opt/ratan-forecast --strip-components=1
  elif [ ! -d /opt/ratan-forecast/src ]; then
    git clone -q "https://x-access-token:${GH_TOKEN}@${FC_REPO}" /opt/ratan-forecast
    git -C /opt/ratan-forecast remote set-url origin "https://${FC_REPO}"   # do not keep the token
  fi
  [ -d /opt/ratan-forecast/.venv ] || python3 -m venv /opt/ratan-forecast/.venv
  /opt/ratan-forecast/.venv/bin/pip install -q --upgrade pip
  /opt/ratan-forecast/.venv/bin/pip install -q -e "/opt/ratan-forecast[images]"
  ln -sfn /opt/ratan-forecast/.venv/bin/ratan-forecast /usr/local/bin/ratan-forecast
  (cd /opt/ratan-forecast && .venv/bin/python -m unittest discover -s tests -q) || echo "WARNING: ratan-forecast tests failed"
  # database prognoz, role prognoz; password generated once and kept in /etc/prognoz/db.env (root only)
  install -d -m 700 /etc/prognoz
  if [ ! -f /etc/prognoz/db.env ]; then
    PW=$(head -c 18 /dev/urandom | base64 | tr -d '/+=')
    printf 'PGHOST=127.0.0.1\nPGDATABASE=prognoz\nPGUSER=prognoz\nPGPASSWORD=%s\n' "$PW" > /etc/prognoz/db.env
    chmod 600 /etc/prognoz/db.env
    su postgres -c "psql -q -c \"create role prognoz login password '$PW'\""
    su postgres -c "createdb -O prognoz prognoz"
    set -a; . /etc/prognoz/db.env; set +a
    psql -q -v ON_ERROR_STOP=1 -f /opt/ratan-forecast/sql/001_forecast.sql
  fi
  echo "ratan-forecast: $(ratan-forecast --help | head -1)"
fi
echo "setup done"
