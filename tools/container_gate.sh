#!/bin/sh
# Container gate (M1 onward): build the unchanged Dockerfile, start it, run the organisers' checker live,
# check FTS5 inside the image, stop it. Usage: sh tools/container_gate.sh
# docker is not on PATH on this Mac, so the Docker.app folder is added here (runbook).
set -u
export PATH=/Applications/Docker.app/Contents/Resources/bin:$PATH
# On this Mac docker-credential-desktop can hang and block every registry call. The base image is public,
# so use an empty, credential-free docker config (no secrets are read or written) with the same plugins/socket.
mkdir -p /tmp/dockercfg && echo '{"auths":{}}' > /tmp/dockercfg/config.json
ln -sfn "$HOME/.docker/cli-plugins" /tmp/dockercfg/cli-plugins
export DOCKER_CONFIG=/tmp/dockercfg DOCKER_HOST=unix://$HOME/.docker/run/docker.sock
cd "$(dirname "$0")/.." || exit 2
rc=0
docker compose up --build -d || { echo "GATE FAIL: build/start"; exit 1; }
ok=0
for i in $(seq 1 60); do
  if curl -sf http://localhost:8000/health >/dev/null; then ok=1; break; fi
  sleep 2
done
if [ "$ok" != 1 ]; then echo "GATE FAIL: /health never answered"; docker compose logs --tail 40 memory; docker compose down; exit 1; fi
.venv/bin/python scripts/check_submission.py . --live http://localhost:8000 || rc=1
docker compose exec -T memory python -c "import sqlite3; c=sqlite3.connect(':memory:'); c.execute('create virtual table t using fts5(a)'); print('FTS5 present, sqlite', sqlite3.sqlite_version)" || rc=1
curl -sf http://localhost:8000/ui/state >/dev/null && echo "ui routes answer" || { echo "GATE FAIL: /ui/state"; rc=1; }
docker compose down
if [ "$rc" = 0 ]; then echo "GATE OK"; else echo "GATE FAIL"; fi
exit $rc
