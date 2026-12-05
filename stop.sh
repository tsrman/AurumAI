#!/usr/bin/env bash
# Stops a Compose installation, including the conversation runners.
#
# The backend creates runners through the Docker API, so Compose does not manage
# them and `docker compose down` leaves them, and their network, behind.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: ./stop.sh [--force] [-v|--volumes] [--remove-orphans] [-t|--timeout SECONDS]

Stops the backend, removes this installation's conversation runners and runs
`docker compose down`. Anything a runner is doing is lost.

  --force          stop without checking for questions waiting for a user's answer
  -v, --volumes    also delete the data volumes (passed to docker compose down)

Select Compose files, project and profiles with COMPOSE_FILE,
COMPOSE_PROJECT_NAME and COMPOSE_PROFILES, as for `docker compose` itself.
USAGE
}

force=false
down_args=()
while (( $# )); do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --force) force=true ;;
    -v|--volumes|--remove-orphans) down_args+=("$1") ;;
    -t|--timeout)
      if [[ ! "${2:-}" =~ ^[0-9]+$ ]]; then
        echo "$1 needs a number of seconds" >&2; exit 2
      fi
      down_args+=("$1" "$2"); shift ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

cd "$(dirname "${BASH_SOURCE[0]}")"

# The runner network of this installation: what the backend was started with,
# otherwise what Compose would resolve. Only this variable is read.
network=""
backend=$(docker compose ps --all --quiet backend)
if [[ -n "$backend" ]]; then
  network=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$backend" \
    | sed -n 's/^APP_DOCKER_NETWORK=//p')
fi
if [[ -z "$network" ]]; then
  network=${RUNNER_DOCKER_NETWORK:-}
  if [[ -z "$network" && -f .env ]]; then
    network=$(sed -n 's/^RUNNER_DOCKER_NETWORK=//p' .env | tail -n 1 | tr -d "\"'\r")
  fi
  network=${network:-aurum-ai_runner-net}
fi

list_runners() {
  docker ps --all --quiet \
    --filter label=aurum-ai.component=conversation-runner \
    --filter "network=$network"
}

refuse() {
  echo "$1" >&2
  echo "Nothing was stopped. ./stop.sh --force stops anyway; unfinished turns are lost." >&2
  exit 1
}

# A turn waiting for the user's answer lives in its runner. Do not end it
# unnoticed, and do not guess when the database cannot tell.
if [[ "$force" == false ]]; then
  if [[ -n "$(docker compose ps --quiet --status running postgres)" ]]; then
    waiting=$(docker compose exec -T postgres psql -U postgres -d aurum_ai -tAc \
        "SELECT count(*) FROM public.protected_interaction_waits(NULL, 300)") \
      || refuse "Could not check for questions waiting for a user's answer."
    [[ "$waiting" == 0 ]] \
      || refuse "Questions waiting for or processing a user's answer: $waiting."
  else
    runners=$(list_runners)
    [[ -z "$runners" ]] || refuse "Runners exist but the database is not running, so waiting \
questions cannot be checked. Start it with: docker compose up -d --wait postgres"
  fi
fi

# First the backend, so that it cannot refill the runner pool.
docker compose stop backend

runners=$(list_runners)
if [[ -n "$runners" ]]; then
  mapfile -t ids <<<"$runners"
  echo "Removing ${#ids[@]} conversation runner(s) on $network"
  docker rm --force "${ids[@]}" >/dev/null
fi

docker compose down ${down_args[@]+"${down_args[@]}"}
