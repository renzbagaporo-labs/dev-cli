#!/usr/bin/env bash
# Usage: tests/container.sh [command...]
# Runs the tests, or the command given, in a container that has the tools they
# need, the repository read-only at /repo and no network but its own loopback.
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
image=dev-cli-tests
docker build -q -t "$image" -f "$repo/tests/Dockerfile" "$repo" >/dev/null
[[ $# -gt 0 ]] || set -- python3 tests/run.py
exec docker run --rm --init --network none -e PYTHONDONTWRITEBYTECODE=1 -e TEST_WORKERS \
  -v "$repo:/repo:ro" "$image" "$@"
