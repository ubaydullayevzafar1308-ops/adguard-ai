#!/usr/bin/env bash
# Выполняется на сервере (вызывает deploy.sh).
set -euo pipefail
S=$([ "$(id -u)" = 0 ] || echo sudo)

set_env() { { grep -v "^$1=" .env || true; echo "$1=$2"; } > .env.tmp; mv .env.tmp .env; }
make_env() { # свои случайные секреты на каждый сервер; существующий .env не перезаписывается
  [ -f .env ] && return
  umask 077
  cp .env.example .env
  for k in API_TOKEN_INSPECTOR API_TOKEN_ADMIN PHONE_HMAC_SECRET; do set_env "$k" "$(openssl rand -hex 24)"; done
  set_env WITH_ML 1
  local ip; ip=$(curl -4 -fsS https://api.ipify.org)
  set_env SITE_ADDRESS "${DOMAIN:-${ip//./-}.sslip.io}"
}
[ "${1:-}" = env-only ] && { make_env; exit; }

command -v docker >/dev/null || curl -fsSL https://get.docker.com | $S sh
make_env
DC="$S docker compose -f docker-compose.yml -f deploy/docker-compose.prod.yml"

$DC build
$DC up -d postgres sandbox api caddy
if [ ! -f .demo-loaded ]; then # демо-кейсы раньше реальных постов, чтобы не ждали в общей очереди
  $DC run --rm worker-pipeline python -m kuzatuv.demo 2>&1 | tail -n 4 | cut -c1-300
  touch .demo-loaded
fi
$DC up -d worker-pipeline
if [ "${CRAWL:-1}" = 1 ]; then $DC up -d worker-collector; else $DC stop worker-collector; fi

$DC ps --format '{{.Service}}: {{.Status}}'
echo
echo "Готово: https://$(grep '^SITE_ADDRESS=' .env | cut -d= -f2)/"
echo "Токен инспектора — на сервере в ~/kuzatuv/.env, строка API_TOKEN_INSPECTOR"
