##!/bin/sh
#set -eu
#
## Wait for MySQL, then apply pending Alembic migrations before serving.
#python /app/docker/wait_for_db.py
#
#echo "[entrypoint] applying database migrations..."
#alembic upgrade head
#
#exec uvicorn app.main:app \
#    --host 0.0.0.0 \
#    --port 8000 \
#    --workers "${UVICORN_WORKERS:-1}" \
#    --proxy-headers \
#    --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}"

##!/bin/sh
set -eu

# Wait for MySQL, then apply pending Alembic migrations before serving.
python /app/docker/wait_for_db.py

echo "[entrypoint] applying database migrations..."
alembic upgrade head

set -- uvicorn app.main:app \
    --host 0.0.0.0 \
    --port 8000 \
    --workers "${UVICORN_WORKERS:-1}" \
    --proxy-headers \
    --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}"

if [ -n "${SSL_CERTFILE:-}" ] && [ -n "${SSL_KEYFILE:-}" ]; then
    set -- "$@" \
        --ssl-certfile "$SSL_CERTFILE" \
        --ssl-keyfile "$SSL_KEYFILE"
fi

exec "$@"