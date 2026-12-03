#!/usr/bin/env bash
# Деплой Kuzatuv на чистый Ubuntu/Debian-сервер: ./deploy/deploy.sh user@ip
# Отдельный ключ: SSH_KEY=~/.ssh/kuzatuv ./deploy/deploy.sh user@ip
# Повторный запуск обновляет код, данные и токены на сервере сохраняются. CRAWL=0 — без опроса реальных каналов.
set -euo pipefail
TARGET="${1:?Использование: ./deploy/deploy.sh user@ip}"
cd "$(dirname "$0")/.."
SSH="ssh -o StrictHostKeyChecking=accept-new ${SSH_KEY:+-i $SSH_KEY}"

$SSH "$TARGET" 'command -v rsync >/dev/null || { S=$([ "$(id -u)" = 0 ] || echo sudo); $S apt-get update -qq && $S apt-get install -y -qq rsync; }; mkdir -p ~/kuzatuv'
# .env (локальные токены) на сервер не копируется: там создаются свои.
rsync -az --delete -e "$SSH" \
  --exclude .env --exclude .demo-loaded --exclude .git --exclude .venv --exclude .claude --exclude eval \
  --exclude tests --exclude docs --exclude data/blobs --exclude frontend/screenshots --exclude '*.docx' \
  --exclude urbanad-prototype.html --exclude __pycache__ --exclude '.*_cache' \
  ./ "$TARGET:kuzatuv/"
$SSH "$TARGET" "cd ~/kuzatuv && CRAWL=${CRAWL:-1} bash deploy/remote.sh"
