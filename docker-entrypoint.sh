#!/bin/sh
# Make the data folders writable, then run the app as an ordinary user, never as root.
set -e
uid="${PUID:-1000}"
gid="${PGID:-1000}"
if [ "$(id -u)" = "0" ]; then
  mkdir -p /data /secrets /models
  for folder in /data /secrets /models; do
    if [ "$(stat -c %u "$folder")" != "$uid" ]; then
      chown -R "$uid:$gid" "$folder" || echo "Could not change the owner of $folder" >&2
    fi
  done
  exec setpriv --reuid="$uid" --regid="$gid" --clear-groups "$@"
fi
exec "$@"
