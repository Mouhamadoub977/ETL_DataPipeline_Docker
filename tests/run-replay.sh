#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project="etl-replay-$(date +%s)-$$"
REPLAY_PASSWORD="$(od -An -N16 -tx1 /dev/urandom | tr -d '[:space:]')"
export REPLAY_PASSWORD
compose() {
  docker compose -p "$project" -f tests/compose.replay.yml "$@"
}
trap 'compose down --volumes' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
compose up --build --abort-on-container-exit --exit-code-from replay
