#!/bin/sh
set -eu

password="$(jq -er '.admin_password | select(type == "string" and length >= 20 and test("^[A-Za-z0-9._-]+$"))' /data/options.json 2>/dev/null)" || {
  echo "Set admin_password to 20+ characters using letters, numbers, dot, underscore, or hyphen in the app options." >&2
  exit 1
}

if ! id owntone >/dev/null 2>&1; then
  adduser -D -g owntone -h /dev/null -s /sbin/nologin owntone
fi

mkdir -p /etc/owntone /data/cache
umask 077
cat > /etc/owntone/owntone.conf <<EOF
general {
  uid = "owntone"
  db_path = "/data/cache/database.db"
  db_backup_path = "/data/cache/database.bak"
  logfile = "/dev/stderr"
  loglevel = log
  cache_dir = "/data/cache"
  admin_password = "$password"
  trusted_networks = { "localhost" }
}

library {
  name = "Vinyl Turntable POC"
  port = 3689
  directories = { "/srv/media" }
  radio_playlists = true
}

audio {
  type = "disabled"
}

mpd {
  port = 0
  http_port = 0
}
EOF

chmod 0600 /etc/owntone/owntone.conf
chown -R owntone:owntone /etc/owntone /data/cache
exec /sbin/init
