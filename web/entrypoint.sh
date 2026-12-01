#!/bin/sh
set -eu

# Sufixo da porta no redirect: vazio quando o TLS está em 443 (padrão da
# web), `:porta` quando o compose publica `WEB_PORT` em outra porta.
if [ "${HTTPS_PORT:-443}" = "443" ]; then
    PORTA_HTTPS=""
else
    PORTA_HTTPS=":${HTTPS_PORT}"
fi
export PORTA_HTTPS

# Renderiza a configuração com a credencial do ambiente; nada entra no repositório.
envsubst '${API_AUTH_TOKEN} ${PORTA_HTTPS}' \
    < /etc/nginx/templates/default.conf.template \
    > /etc/nginx/conf.d/default.conf

exec "$@"
