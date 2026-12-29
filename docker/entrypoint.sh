#!/bin/sh
set -e

# Turn these on for one service only, so that replicas do not run them at the same time.
if [ "${RUN_MIGRATIONS:-false}" = "true" ]; then
  python app/manage.py migrate --noinput
fi
if [ "${COLLECT_STATIC:-false}" = "true" ]; then
  python app/manage.py collectstatic --noinput
fi

exec "$@"
