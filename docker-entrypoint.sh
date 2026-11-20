#!/bin/sh
set -eu

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
PORT="${PORT:-8080}"
DATA_DIR="${DATA_DIR:-/config/data}"

# Create/resolve group matching PGID
if ! getent group "${PGID}" >/dev/null 2>&1; then
  addgroup -g "${PGID}" -S opencamp
fi
GROUP_NAME="$(getent group "${PGID}" | cut -d: -f1)"

# Create/resolve user matching PUID
if ! getent passwd "${PUID}" >/dev/null 2>&1; then
  adduser -u "${PUID}" -G "${GROUP_NAME}" -S -D -H opencamp
fi

mkdir -p "${DATA_DIR}"
chown -R "${PUID}:${PGID}" /config

exec su-exec "${PUID}:${PGID}" uvicorn server:app --host 0.0.0.0 --port "${PORT}"
