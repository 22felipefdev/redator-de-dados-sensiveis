#!/bin/sh
set -eu

# Renderiza a configuração com a credencial do ambiente; nada entra no repositório.
envsubst '${API_AUTH_TOKEN}' \
    < /etc/nginx/templates/default.conf.template \
    > /etc/nginx/conf.d/default.conf

exec "$@"
