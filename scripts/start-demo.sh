#!/bin/sh
set -eu

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ "$#" -gt 1 ]; then
    printf 'Использование: %s [путь-к-.env]\n' "$0" >&2
    exit 2
fi
env_file=${1:-"$project_dir/.env"}

# The initializer must run only as the explicit foreground command below.
export COMPOSE_PROFILES=
compose() {
    docker compose --env-file "$env_file" --project-directory "$project_dir" "$@"
}

compose up -d --build --wait
compose --profile demo run --rm --no-deps --build demo-init
compose up -d --force-recreate --no-deps --wait training engagement
compose exec -T training python -m backend.demo.init_demo --check-models training
compose exec -T engagement python -m backend.demo.init_demo --check-models engagement
