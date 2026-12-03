#!/bin/sh
set -eu

if [ "${HTTPS_PORT:-443}" = "443" ]; then
    PORTA_HTTPS=""
else
    PORTA_HTTPS=":${HTTPS_PORT}"
fi
export PORTA_HTTPS

envsubst '${API_AUTH_TOKEN} ${PORTA_HTTPS}' \
    < /etc/nginx/templates/default.conf.template \
    > /etc/nginx/conf.d/default.conf

exec "$@"
