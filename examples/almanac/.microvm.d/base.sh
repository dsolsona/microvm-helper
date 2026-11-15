#!/usr/bin/env bash
set -euo pipefail
# Only known development caches may survive in a reusable Almanac base.
for container in $(docker container ls -aq); do
    test "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$container")" = almanac-dev || {
        echo 'Seed has application containers; use a clean seed' >&2; exit 1;
    }
done
for volume in $(docker volume ls -q); do
    case "$volume" in
        almanac-dev_go-mod|almanac-dev_go-build|almanac-dev_npm-cache|almanac-dev_web-node-modules|almanac-dev_openapi-node-modules|almanac-dev_web-test-results) ;;
        *) echo 'Seed has application volumes; use a clean seed' >&2; exit 1 ;;
    esac
done
make setup
make stop-dev
