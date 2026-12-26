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
  # Files are moved out of the inbox, which Docker creates as root when it is missing. Any other owner is left alone.
  if [ -d /inbox ] && [ "$(stat -c %u /inbox)" = "0" ]; then
    chown "$uid:$gid" /inbox || echo "Could not change the owner of /inbox" >&2
  fi
  exec setpriv --reuid="$uid" --regid="$gid" --clear-groups "$@"
fi
exec "$@"
