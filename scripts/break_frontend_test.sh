#!/usr/bin/env bash
set -euo pipefail

ENV_ARGS=""
if [[ -f ".env" ]]; then
  ENV_ARGS="--env-file .env"
fi

if [[ "${1:-}" == "--restore" ]]; then
  echo "Restoring healthy frontend build (relative /api/)..."
  WEB_API_BASE_URL="" ALLOW_UNSAFE_BUNDLE="false" \
    docker compose ${ENV_ARGS} -f infra/docker-compose.yml --profile synthetic up -d --build nginx synthetic-probe
else
  echo "Breaking frontend API address to http://localhost:9999 for incident alert drill..."
  WEB_API_BASE_URL="http://localhost:9999" ALLOW_UNSAFE_BUNDLE="true" \
    docker compose ${ENV_ARGS} -f infra/docker-compose.yml --profile synthetic up -d --build nginx synthetic-probe
fi

echo "Watch Prometheus alerts at http://127.0.0.1:9090/alerts"
echo "Expected alert within ~3-5 minutes when broken: SyntheticGenerateCheckFailing"
