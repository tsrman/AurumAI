# AurumAI Hermes Agent sandbox

The fixed image skill-executor runs for a Hermes Agent session
([design](../docs/HERMES_AGENT.md)). It contains
[Hermes Agent](https://github.com/NousResearch/hermes-agent) (MIT, Nous Research),
run from the release's source tree (its GitHub tag archive, verified by sha256),
with every dependency pinned by hash and installed as a wheel, plus `git`, `curl`
and CA certificates. There are no compilers: packages without a wheel for the platform
cannot be installed by the agent.

skill-executor starts it with no capabilities, no new privileges, a read-only root
filesystem, a tmpfs `/tmp`, CPU, memory and PID limits, a workspace volume at
`/workspace` and an internal network of its own whose only way out is
hermes-egress. Before the container starts it places the platform-generated
config (`/workspace/.hermes/config.yaml`, with the session token and the local API
server key) and the egress proxy URL in the workspace, never in the environment.
`start.sh` waits for them and runs `hermes gateway run`; Hermes's API server
listens on 127.0.0.1 only. `hermes_relay.py` (`hermes-relay`) is the only way
skill-executor talks to it, through `docker exec`.

## The `hsr` variant (experimental)

[hsr](https://github.com/tsrman/hermes-rs) (MIT) is a Rust rewrite of Hermes
Agent. The `Dockerfile` can build the same image around its release binary, which
runs as `hermes`, so the platform, `start.sh` and the relay are used unchanged.
Select it in `.env` and rebuild; running sandboxes keep their image until they are
recreated:

```bash
HERMES_SANDBOX_RUNTIME=hsr
docker compose -f docker-compose.yml -f docker-compose.hermes.yml --profile build build hermes-sandbox
```

Hermes Agent stays the default, and only it is published: use `--build` or the
command above, because `docker compose pull` fetches the Hermes Agent image under
the same name. The variant differs as follows.

- The binary replaces Hermes's source tree; the pinned release's bundled skills
  stay in `/opt/hermes/skills`, and `start.sh` seeds them into the profile.
- The Python libraries are the same as in the default image.
- Terminal commands get only the environment the platform names in
  `terminal.env_passthrough`.
- `hsr` cannot write the schema 32 `state.db` Hermes Agent keeps. On the first
  start of an existing workspace `start.sh` has `hsr sessions migrate` write a
  copy, which replaces the database; the original stays as `state.db.v32` and
  counts toward the workspace size. Hermes Agent 0.22.5 read the migrated
  database in a switch back to it (checked on a test profile, not on long-lived
  workspaces). If the migration fails, the database is left as it was and runs in
  that sandbox fail with `hsr`'s read-only schema error.

Checked with `hsr` 0.7.40: the sandbox acceptance (`HERMES_SANDBOX_RUNTIME=hsr ./smoke-test-hermes-sandbox.sh`)
passes, with the deterministic test gateway. 0.7.37 to 0.7.40 port upstream v1.0 security and gateway
changes, add OCR helpers to `execute_code` and `/browser` to the GUI (the platform uses neither the GUI nor
the browser toolset); an existing session database of schema 33 stays as it is.

With 0.7.36, not repeated on 0.7.40 (the gateway's run events did not change): the card of a command in the chat opens to show the
command, its status, its time (0.2 s) and its result summary (`exit 0`), with a key in the command removed.
Since 0.7.36 the gateway's run events carry the call's `preview`, `duration` and `is_error` as Hermes Agent's do
(0.7.35 sent the tool name only). The checks below were made with 0.7.31 and not repeated.
Since 0.7.31 `hsr` also gained a per-read HTTP timeout with a configurable `model.timeout`, live
tool-call progress while streaming, and gateways and servers the platform does not use.

Checked with `hsr` 0.7.31: in 40-turn conversations sent straight
to the Runs API with one real model (`deepseek-flash-1017`), compression forced by a low
`compression.threshold_tokens` kept the planted facts. `hsr` reuses an earlier summary there: two runs
at 30,000 tokens made 16 summary calls each (28 with 0.7.30) and two at 50,000 made one each (12).
With the platform's configuration this model's 1M window was not filled, so compression did not run.
In 2 of 35 turns that asked for the terminal the model answered with an invented result without
calling it; 0.7.30 runs showed the same count, and the cause is unknown. The real-model browser
scenario and `pip` through the egress proxy were last run with 0.7.30.

Not yet verified with `hsr`: long conversations through the platform's UI, other
models, `npm` through the egress proxy, and `arm64`.

To upgrade it, set `HSR_VERSION`, `HSR_SHA256_AMD64` and `HSR_SHA256_ARM64` to the
release's `*-unknown-linux-musl.tar.gz.sha256` values and run the acceptance with
`HERMES_SANDBOX_RUNTIME=hsr ./smoke-test-hermes-sandbox.sh`.

## Upgrading Hermes Agent

Upgrading Hermes is a deliberate change. Hermes ships no package (its wheel build
refuses outside Nix), so set `HERMES_VERSION` and `HERMES_SHA256` in the
`Dockerfile` to the new tag and the sha256 of
`https://github.com/NousResearch/hermes-agent/archive/refs/tags/v<version>.tar.gz`,
then regenerate `requirements.txt` from that release's own `uv.lock`, and
`requirements-data.txt` (the data libraries in `requirements-data.in`, resolved
within those pins), with

```bash
./update-requirements.sh
```

and re-run `./smoke-test-hermes-sandbox.sh`, because Hermes's configuration keys
and API server behavior are what the sandbox relies on.

## The relay

`hermes_relay.py` (Python) is the relay of the image that has CPython. `relay/` is its Rust twin
(`hermes-relay`, a static binary with no interpreter), for an image that has none. Both answer to
the same tests, `scripts/tests/test_hermes_sandbox_image.py`, which build the crate with `cargo`;
a change to one belongs in the other. Build it with
`cargo build --release --locked --manifest-path relay/Cargo.toml`.
