# AurumAI Hermes Agent sandbox

The fixed image skill-executor runs for a Hermes Agent session
([design](../docs/HERMES_AGENT.md)). It contains
[hsr](https://github.com/tsrman/hermes-rs) (MIT), a Rust rewrite of
[Hermes Agent](https://github.com/NousResearch/hermes-agent) (MIT, Nous Research),
as the release's static binary verified by sha256, with the Python libraries, `git`,
`curl` and CA certificates. Hermes Agent itself, run from the release's source tree
(its GitHub tag archive, verified by sha256, with every dependency pinned by hash and
installed as a wheel), is the other variant (below). There are no compilers: packages
without a wheel for the platform cannot be installed by the agent.

skill-executor starts it with no capabilities, no new privileges, a read-only root
filesystem, a tmpfs `/tmp`, CPU, memory and PID limits, a workspace volume at
`/workspace` and an internal network of its own whose only way out is
hermes-egress. Before the container starts it places the platform-generated
config (`/workspace/.hermes/config.yaml`, with the session token and the local API
server key) and the egress proxy URL in the workspace, never in the environment.
`start.sh` waits for them and runs `hermes gateway run`; Hermes's API server
listens on 127.0.0.1 only. `hermes_relay.py` (`hermes-relay`) is the only way
skill-executor talks to it, through `docker exec`.

## The runtimes: `hsr` (default) and Hermes Agent

The `Dockerfile` builds the same image around either agent, which runs as `hermes`,
so the platform, `start.sh` and the relay are the same for both. `hsr`, a Rust
rewrite of Hermes Agent, is the default and the published image's agent
(`HERMES_RUNTIME=hsr`). `HERMES_SANDBOX_RUNTIME=hermes` in `.env` builds the image
around Hermes Agent 0.22.5 instead; Hermes Agent is no longer published, so use
`--build` or the command below, because `docker compose pull` fetches the published
`hsr` image under the same name. Running sandboxes keep their image until they are
recreated:

```bash
HERMES_SANDBOX_RUNTIME=hermes
docker compose -f docker-compose.yml -f docker-compose.hermes.yml --profile build build hermes-sandbox
```

A `.env` copied from an older `.env.example` sets `HERMES_SANDBOX_RUNTIME=hermes`
and keeps building Hermes Agent until the line is changed or removed. `hsr` differs as
follows.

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

Checked with `hsr` 0.7.46: the sandbox acceptance (`./smoke-test-hermes-sandbox.sh`)
passes, with the deterministic test gateway. 0.7.37 to 0.7.46 port upstream v1.0 security and gateway
changes, add OCR helpers to `execute_code` and `/browser` to the GUI (the platform uses neither the GUI nor
the browser toolset), and refuse `pip install` inside `execute_code`'s embedded Python (the agent's
terminal, where the platform has it install packages through hermes-egress, is not affected); an
existing session database of schema 33 stays as it is.

With 0.7.36, not repeated on 0.7.46 (the gateway's run events did not change): the card of a command in the chat opens to show the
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
models, `npm` through the egress proxy, and `arm64` (the published image is
`amd64` only; an `arm64` build checks the archive's hash and nothing more).

To upgrade it, set `HSR_VERSION`, `HSR_SHA256_AMD64` and `HSR_SHA256_ARM64` to the
release's `*-unknown-linux-musl.tar.gz.sha256` values and run the acceptance with
`./smoke-test-hermes-sandbox.sh`.

## The minimal variant: no Python, Node.js or browser

`Dockerfile.minimal` builds a second image, `aurum-ai-hermes-sandbox-minimal`, for deployments
that want the agent to run without CPython. It holds `hsr` built from its source archive (verified
by hash) with the embedded RustPython the release binaries leave out, the Rust relay, a shell, `curl`,
`git` and CA certificates, on `debian:trixie-slim`. There is no `python3`, `pip`, Node.js, `npm`,
Chromium or compiler, and `PATH` leaves out the workspace's own bin directory, so a program the
agent downloads is never an interpreter `execute_code` picks.

What the agent can do there: `execute_code` runs the embedded interpreter, with the standard
library and the `hermes_tools` helpers (spreadsheets, documents, presentations, PDF text and images,
OCR through `vision_analyze`, HTTP requests); the shell, `curl` and `git` work as before. What it
cannot: use pandas, matplotlib or any other package (nothing installs), draw charts, run or check a
web app, or share a preview. The platform tells the agent so
(`SKILL_EXECUTOR_HERMES_SANDBOX_PROFILE=minimal`). The bundled Hermes skills are still seeded, and
many of them call Python, `pip` or `npm`, which fail here.

This is a smaller image with fewer interpreters to abuse, not an OS-level guarantee: the agent keeps
a shell and `curl`, and with the egress mode `packages` or `public` it can download and run programs
that need no interpreter. The sandbox's isolation (no capabilities, a read-only root filesystem, an
internal network behind hermes-egress) is the same as the standard image's.

Build it and tell skill-executor which image it runs, in `.env`:

```bash
HERMES_SANDBOX_IMAGE=aurum-ai-hermes-sandbox-minimal:latest
HERMES_SANDBOX_PROFILE=minimal
docker compose -f docker-compose.yml -f docker-compose.hermes.yml --profile build build hermes-sandbox-minimal
```

On Kubernetes set `hermes.sandbox.image.repository=aurum-ai-hermes-sandbox-minimal` and
`hermes.sandbox.profile=minimal`. Workspaces of the other image work in it: the first start migrates a
Hermes Agent session database as the `hsr` variant above does (through `hermes-relay migrate-state`).

To offer both images and let administrators choose who gets which, keep the standard one as
`HERMES_SANDBOX_IMAGE` and name the minimal one in `HERMES_SANDBOX_MINIMAL_IMAGE` (on Kubernetes
`hermes.sandbox.minimalImage.repository`), leaving the profile `standard`. Each sandbox then runs the image
of its variant and is told what that image holds: the organization, the agent and the user's
`hermes.sandbox.standard` capability decide (`docs/guides/hermes-agent.md#which-sandbox-people-get`).
A sandbox keeps its variant for its life; a session whose variant changed gets a new sandbox from the
snapshot of the old one. Not run with a real model or on Kubernetes; the variant choice is covered by the
executor's, tool-worker's and backend's tests and the chart's rendering.

The `hsr` version is the `Dockerfile`'s: upgrade it there, and set `HSR_SOURCE_SHA256` in
`Dockerfile.minimal` to the `sha256sum` of `https://github.com/tsrman/hermes-rs/archive/refs/tags/v<version>.tar.gz`.
`HERMES_RUST_IMAGE` and `HERMES_MINIMAL_BASE_IMAGE` name the toolchain and base images (a mirror's, for
instance). The build needs a Rust toolchain image and crates.io (see `docs/AIR_GAPPED.md`), and the first build
compiles hsr, which takes several minutes. Checked: see the acceptance below.

## Upgrading Hermes Agent

Upgrading Hermes Agent (the `hermes` variant, and the source of the bundled skills `hsr` seeds) is a deliberate change. Hermes ships no package (its wheel build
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
