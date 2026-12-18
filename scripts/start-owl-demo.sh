#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
# An explicit project name takes precedence over COMPOSE_PROJECT_NAME in .env.
# Use dedicated host ports and project-scoped volumes for the educational data.
WEB_PORT=5488 MAILPIT_PORT=8488 PUBLIC_ORIGIN=http://127.0.0.1:5488 docker compose -p sportclubai-owl-demo -f compose.yaml -f compose.owl-demo.yaml up -d --build --wait
printf '%s\n' 'Учебный OWL: http://127.0.0.1:5488'
