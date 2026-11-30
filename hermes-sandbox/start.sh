#!/bin/sh
# Hermes sandbox entrypoint. skill-executor places the platform-generated
# config (model endpoint, session token, API server key) and the egress proxy
# URL in the workspace before the container starts; nothing secret is in the
# container's environment, where `docker inspect` shows it.
set -eu
mkdir -p "$HERMES_HOME" "$HOME" /workspace/.aurum
# With a tmpfs workspace the files arrive after the start, behind a restored
# snapshot of up to the snapshot bound, so this waits as long as a restore may
# take (SKILL_EXECUTOR_HERMES_SNAPSHOT_TIMEOUT_SECONDS, fifteen minutes).
for _ in $(seq 9000); do
    [ -s "$HERMES_HOME/config.yaml" ] && [ -s /workspace/.aurum/proxy ] && break
    sleep 0.1
done
[ -s "$HERMES_HOME/config.yaml" ] || { echo "no platform config" >&2; exit 1; }
proxy=$(cat /workspace/.aurum/proxy)
# Only HTTPS goes through the CONNECT proxy; the platform endpoint is plain
# HTTP to hermes-egress and must never be proxied.
export HTTPS_PROXY="$proxy" https_proxy="$proxy" NO_PROXY="hermes-egress,localhost,127.0.0.1" no_proxy="hermes-egress,localhost,127.0.0.1"
export PIP_PROXY="$proxy" NPM_CONFIG_HTTPS_PROXY="$proxy" NPM_CONFIG_NOPROXY="hermes-egress,localhost,127.0.0.1"
# For hsr only (the Dockerfile's hsr stage sets the variable).
# It opens the schema 32 database Hermes Agent wrote read-only, so every run of
# such a workspace would fail: its own command writes a migrated copy, which
# takes the database's place. The original stays as state.db.v32.
if [ -n "${AURUM_HERMES_SEED_SKILLS:-}" ] && [ -f "$HERMES_HOME/state.db" ]; then
    python3 - "$HERMES_HOME/state.db" <<'PY' || echo "state.db was not migrated" >&2
import os
import sqlite3
import subprocess
import sys

path = sys.argv[1]
source = sqlite3.connect(path)
if source.execute("SELECT version FROM schema_version").fetchone()[0] != 32:
    sys.exit(0)
copy = path + ".migrated"
if os.path.exists(copy):
    os.remove(copy)
if subprocess.run(["hermes", "sessions", "migrate", "--output", copy], stdout=subprocess.DEVNULL).returncode:
    if os.path.exists(copy):
        os.remove(copy)
    sys.exit(1)
original = sqlite3.connect(path + ".v32")
source.backup(original)
original.close()
# Leaves no write-ahead log that SQLite could apply to the new database.
source.execute("PRAGMA journal_mode=DELETE")
source.close()
os.replace(copy, path)
PY
fi
# hsr, unlike Hermes Agent, does not seed the image's bundled skills itself. A
# repeated sync keeps the user's edits and deletions.
if [ -n "${AURUM_HERMES_SEED_SKILLS:-}" ]; then
    hermes skills sync --from-dir /opt/hermes/skills >/dev/null || echo "bundled skills were not seeded" >&2
fi
exec hermes gateway run
