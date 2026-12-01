#!/bin/sh
set -eu

DATA="${DATA_DIR:-/var/data}"
mkdir -p "$DATA"

if [ "$(id -u)" = "0" ]; then
    # Perbaiki kepemilikan hanya bila perlu (hindari chown -R berat di setiap boot pada disk besar).
    if [ "$(stat -c %u "$DATA")" != "10001" ]; then
        chown -R app:app "$DATA"
    fi
    exec setpriv --reuid=app --regid=app --init-groups "$@"
fi

exec "$@"