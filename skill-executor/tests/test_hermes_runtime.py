"""Hermes sandboxes on a fake Docker daemon: isolation settings, secrets, adoption and reaping."""

from __future__ import annotations

import io
import json
import re
import tarfile
import time
from pathlib import Path
from typing import Any

import pytest
from aiodocker.exceptions import DockerError
from fastapi.testclient import TestClient

from src import hermes_routes
from src.config import Settings
from src.hermes_runtime import (
    CREATED_LABEL,
    LABEL,
    SESSION_LABEL,
    DockerHermesSandboxes,
    HermesSandboxError,
    bounded_json_lines,
    hermes_config,
    resource_name,
)

SESSION = "a" * 32
TOKEN = "hermes-session-token-0123456789"


def _error(status: int, message: str) -> DockerError:
    return DockerError(status, {"message": message})


class FakeContainer:
    def __init__(self, name: str, config: dict[str, Any] | None = None) -> None:
        self.id = f"id-{name}"
        self.name = name
        self.config = config or {}
        self._container = {"Labels": (config or {}).get("Labels", {}), "State": "created"}
        self.archives: list[tuple[str, bytes]] = []
        self.started = False
        self.stopped = False
        self.paused = False
        self.deleted = False

    async def put_archive(self, path: str, data: Any) -> None:
        self.archives.append((path, data if isinstance(data, bytes) else data.read()))

    async def start(self) -> None:
        self.started, self.stopped = True, False
        self._container["State"] = "running"

    async def stop(self, t: int | None = None) -> None:
        self.stopped = True
        self._container["State"] = "exited"

    async def pause(self) -> None:
        self.paused = True
        self._container["State"] = "paused"

    async def delete(self, force: bool = False) -> None:
        self.deleted = True


class FakeNetwork:
    def __init__(self, daemon: FakeDocker, name: str, config: dict[str, Any]) -> None:
        self.daemon, self.name, self.config = daemon, name, config
        self.members: dict[str, dict[str, Any]] = {}

    async def show(self) -> dict[str, Any]:
        return {"Containers": self.members}

    async def connect(self, config: dict[str, Any]) -> None:
        self.members[config["Container"]] = config["EndpointConfig"]

    async def disconnect(self, config: dict[str, Any]) -> None:
        self.members.pop(f"id-{config['Container']}", None)

    async def delete(self) -> bool:
        self.daemon.network_map.pop(self.name, None)
        return True


class FakeVolume:
    def __init__(self, daemon: FakeDocker, name: str) -> None:
        self.daemon, self.name = daemon, name

    async def delete(self, force: bool = False) -> None:
        self.daemon.volume_map.pop(self.name, None)


class FakeDocker:
    def __init__(self) -> None:
        self.container_map: dict[str, FakeContainer] = {"aurum-ai-hermes-egress-guard": FakeContainer("aurum-ai-hermes-egress-guard")}
        self.network_map: dict[str, FakeNetwork] = {}
        self.volume_map: dict[str, dict[str, Any]] = {}
        self.overlaps_left = 0
        self.volume_sizes: dict[str, int] = {}
        self.api_version = "1.56"
        outer = self

        class Containers:
            async def create(self, config: dict[str, Any], name: str) -> FakeContainer:
                container = FakeContainer(name, config)
                outer.container_map[name] = container
                return container

            async def get(self, ref: str) -> FakeContainer:
                for container in outer.container_map.values():
                    if ref in (container.name, container.id) and not container.deleted:
                        return container
                raise _error(404, "no such container")

            async def list(self, all: bool = False, filters: str = "") -> list[FakeContainer]:
                return [c for c in outer.container_map.values() if c._container["Labels"].get(LABEL) == "1" and not c.deleted]

        class Networks:
            async def list(self, filters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
                return [
                    {"Name": n.name, "Labels": n.config.get("Labels", {}), "IPAM": n.config.get("IPAM", {})}
                    for n in outer.network_map.values()
                ]

            async def create(self, config: dict[str, Any]) -> FakeNetwork:
                if outer.overlaps_left:
                    outer.overlaps_left -= 1
                    raise _error(400, "Pool overlaps with other one on this address space")
                network = FakeNetwork(outer, config["Name"], config)
                outer.network_map[config["Name"]] = network
                return network

            async def get(self, name: str) -> FakeNetwork:
                if name not in outer.network_map:
                    raise _error(404, "no such network")
                return outer.network_map[name]

        class Volumes:
            async def create(self, config: dict[str, Any]) -> None:
                outer.volume_map[config["Name"]] = config

            async def get(self, name: str) -> FakeVolume:
                if name not in outer.volume_map:
                    raise _error(404, "no such volume")
                return FakeVolume(outer, name)

            async def list(self, filters: dict[str, Any] | None = None) -> dict[str, Any]:
                return {"Volumes": [{"Name": n, "Labels": c.get("Labels", {})} for n, c in outer.volume_map.items()]}

        self.containers, self.networks, self.volumes = Containers(), Networks(), Volumes()

    async def version(self) -> dict[str, str]:
        return {"ApiVersion": self.api_version}

    async def _query_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert path == "system/df" and params == {"type": "volume"}
        return {"Volumes": [{"Name": n, "UsageData": {"Size": self.volume_sizes.get(n, 0)}} for n in self.volume_map]}


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> tuple[DockerHermesSandboxes, FakeDocker]:
    sandboxes = DockerHermesSandboxes(Settings(hermes_enabled=True))
    daemon = FakeDocker()
    sandboxes._docker = daemon  # type: ignore[assignment]
    sandboxes._ready = True

    async def healthy(sandbox: Any) -> None:
        return None

    monkeypatch.setattr(sandboxes, "_wait_healthy", healthy)
    return sandboxes, daemon


async def _create(sandboxes: DockerHermesSandboxes, session: str = SESSION) -> Any:
    return await sandboxes.create(session_id=session, org_id="org-1", conversation_id="conv-1", token=TOKEN, model="m")


def _files(archive: bytes) -> dict[str, tarfile.TarInfo | bytes]:
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        return {
            member.name: (tar.extractfile(member).read() if member.isfile() else member)  # type: ignore[union-attr]
            for member in tar.getmembers()
        }


@pytest.mark.asyncio
async def test_a_sandbox_gets_its_own_isolated_network_and_a_hardened_container(runtime) -> None:
    sandboxes, daemon = runtime
    sandbox, created = await _create(sandboxes)

    name = resource_name(SESSION)
    network = daemon.network_map[name]
    assert created == "created" and sandbox.network == name
    assert network.config["Internal"] is True
    assert network.config["Options"] == {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"}
    assert network.config["IPAM"]["Config"][0]["Subnet"].endswith("/28")
    assert network.members == {"id-aurum-ai-hermes-egress-guard": {"Aliases": ["hermes-egress"]}}
    host = daemon.container_map[name].config["HostConfig"]
    # Hermes warns as PID 1: its children would never be reaped.
    assert host["Init"] is True
    assert host["CapDrop"] == ["ALL"]
    assert host["SecurityOpt"] == ["no-new-privileges"]
    assert host["ReadonlyRootfs"] is True
    assert host["NetworkMode"] == name
    assert host["Mounts"] == [{"Type": "volume", "Source": name, "Target": "/workspace"}]
    assert host["PidsLimit"] == 512 and host["Memory"] == 2 * 1024**3
    assert daemon.container_map[name].config["User"] == "10001:10001"


@pytest.mark.asyncio
async def test_secrets_reach_the_workspace_only(runtime) -> None:
    sandboxes, daemon = runtime
    await _create(sandboxes)

    container = daemon.container_map[resource_name(SESSION)]
    assert TOKEN not in json.dumps(container.config)
    [(path, archive)] = container.archives
    files = _files(archive)
    config = json.loads(files[".hermes/config.yaml"])  # type: ignore[arg-type]
    assert path == "/workspace" and container.started
    assert config["model"]["api_key"] == TOKEN
    assert config["model"]["base_url"] == "http://hermes-egress:8080/v1/hermes"
    assert config["platforms"]["api_server"]["extra"]["host"] == "127.0.0.1"
    assert len(config["platforms"]["api_server"]["extra"]["key"]) >= 32
    assert files[".aurum/proxy"] == f"http://hermes:{TOKEN}@hermes-egress:3128".encode()
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar.getmembers():
            assert (member.uid, member.gid) == (10001, 10001)
            assert member.mode == (0o700 if member.isdir() else 0o600)


def test_generated_config_disables_unneeded_toolsets() -> None:
    config = hermes_config(Settings(), model="m", token=TOKEN, api_key="k")

    assert config["approvals"] == {"mode": "off"}
    assert {"web", "browser", "cronjob", "computer_use", "connections"} <= set(config["agent"]["disabled_toolsets"])
    assert config["terminal"]["backend"] == "local" and set(config["terminal"]) == {"backend", "env_passthrough"}


def test_generated_config_passes_the_sandbox_environment_to_terminal_commands() -> None:
    """hsr gives a terminal command only the variables listed here (Hermes Agent
    gives it these anyway), so the list follows what the image and start.sh set."""
    image = Path(__file__).resolve().parents[2] / "hermes-sandbox"
    final_stage = re.split(r"^(?=FROM )", (image / "Dockerfile").read_text(), flags=re.M)[-1]
    env_block = re.search(r"^ENV ((?:.*\\\n)*.*)$", final_stage, re.M)
    assert env_block is not None
    from_image = set(re.findall(r"(?:^|\s)([A-Z][A-Z0-9_]*)=", env_block.group(1)))
    exports = "\n".join(re.findall(r"^export (.*)$", (image / "start.sh").read_text(), re.M))
    from_start = set(re.findall(r"(?:^|\s)([A-Za-z_]+)=", exports))

    passed = hermes_config(Settings(), model="m", token=TOKEN, api_key="k")["terminal"]["env_passthrough"]

    # Every command has its own HOME and PATH; HERMES_HOME holds the agent's credentials.
    assert sorted(passed) == sorted((from_image | from_start) - {"HERMES_HOME", "HOME", "PATH"})
    assert {"HTTPS_PROXY", "PIP_PROXY", "PYTHONUSERBASE", "CHROME_BIN"} <= set(passed)


def test_the_minimal_profile_tells_hermes_what_the_image_without_python_holds() -> None:
    from src.hermes_runtime import MINIMAL_SANDBOX_INSTRUCTIONS, SANDBOX_INSTRUCTIONS, sandbox_instructions

    assert sandbox_instructions("standard") == SANDBOX_INSTRUCTIONS
    assert sandbox_instructions("minimal") == MINIMAL_SANDBOX_INSTRUCTIONS
    config = hermes_config(Settings(hermes_sandbox_profile="minimal"), model="m", token=TOKEN, api_key="k")

    assert config["agent"]["system_prompt"] == MINIMAL_SANDBOX_INSTRUCTIONS
    # What stays true of every sandbox, and what the image does not hold.
    for fact in ("/workspace/inputs", "/workspace/outputs", "attach_file", "vision_analyze"):
        assert fact in MINIMAL_SANDBOX_INSTRUCTIONS
    for fact in ("RustPython", "hermes_tools", "xlsx_write", "no Python 3", "no Node.js", "no browser"):
        assert fact in MINIMAL_SANDBOX_INSTRUCTIONS
    for absent in ("pandas", "matplotlib", "Playwright", "chromium", "npm ", "share_preview"):
        assert absent not in MINIMAL_SANDBOX_INSTRUCTIONS
    assert TOKEN not in MINIMAL_SANDBOX_INSTRUCTIONS


def test_generated_config_tells_hermes_about_its_sandbox() -> None:
    from src.hermes_runtime import SANDBOX_INSTRUCTIONS

    config = hermes_config(Settings(), model="m", token=TOKEN, api_key="k")

    assert config["agent"]["system_prompt"] == SANDBOX_INSTRUCTIONS
    for fact in ("/workspace/inputs", "/workspace/outputs", "attach_file", "README.md", "/usr/bin/chromium-headless-shell", "127.0.0.1", "share_preview"):
        assert fact in SANDBOX_INSTRUCTIONS
    # The token never reaches the model's prompt.
    assert TOKEN not in SANDBOX_INSTRUCTIONS


def test_pictures_reach_the_organizations_model_through_the_platform_route() -> None:
    settings = Settings()
    config = hermes_config(settings, model="m", token=TOKEN, api_key="k")

    assert config["agent"]["image_input_mode"] == "text"
    assert config["auxiliary"]["vision"] == {
        "provider": "custom",
        "base_url": settings.hermes_platform_url,
        "model": "m",
        "api_key": TOKEN,
    }


def test_generated_config_lists_the_platform_tools_directly_and_reaches_nothing_else() -> None:
    config = hermes_config(Settings(), model="m", token=TOKEN, api_key="k")

    # Behind Hermes 0.22's tool_search bridge the model would see no platform tool by name.
    assert config["tools"]["tool_search"] == {"enabled": "off"}
    # Nous's remote connector gateway, and update checks.
    assert config["tools"]["connectors"] == {"enabled": False}
    assert config["updates"] == {"check": False}


def test_generated_config_bounds_memory_as_the_platform_stores_it() -> None:
    config = hermes_config(Settings(), model="m", token=TOKEN, api_key="k")

    assert config["memory"] == {
        "memory_enabled": True,
        "user_profile_enabled": True,
        "write_approval": False,
        "memory_char_limit": 2200,
        "user_char_limit": 1375,
        "provider": "",
    }


def test_generated_config_writes_skills_where_the_platform_reads_drafts() -> None:
    config = hermes_config(Settings(), model="m", token=TOKEN, api_key="k")

    assert config["skills"] == {
        "write_approval": False,
        "create_dir": "",
        "external_dirs": ["/workspace/.aurum/platform-skills"],
    }


def test_generated_config_lets_hermes_ask_the_user_until_the_platform_question_expires() -> None:
    config = hermes_config(Settings(), model="m", token=TOKEN, api_key="k")

    assert "clarify" not in config["agent"]["disabled_toolsets"]
    # The API server's own toolset leaves clarify out.
    assert config["platform_toolsets"] == {"api_server": ["hermes-api-server", "clarify"]}
    # Past the platform question's hour, so the platform answers first.
    assert config["agent"]["clarify_timeout"] > 3600


def test_generated_config_reaches_the_platform_tools_through_the_egress() -> None:
    config = hermes_config(Settings(), model="m", token=TOKEN, api_key="k")

    [(name, server)] = config["mcp_servers"].items()
    assert name == "aurum"
    assert server["url"] == "http://hermes-egress:8080/v1/hermes/mcp"
    assert server["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert server["skip_preflight"] is True
    assert server["tools"]["include"] == [
        "knowledge_search", "web_search", "web_read", "generate_image", "edit_image", "list_skills", "run_skill",
        "attach_file", "share_preview",
    ]


@pytest.mark.asyncio
async def test_subnets_skip_used_ranges_and_retry_overlaps(runtime) -> None:
    sandboxes, daemon = runtime
    await _create(sandboxes, "b" * 32)
    daemon.overlaps_left = 2
    await _create(sandboxes, "c" * 32)

    subnets = [n.config["IPAM"]["Config"][0]["Subnet"] for n in daemon.network_map.values()]
    assert len(set(subnets)) == 2


@pytest.mark.asyncio
async def test_an_exhausted_pool_refuses(runtime) -> None:
    sandboxes, daemon = runtime
    sandboxes._settings = Settings(hermes_enabled=True, hermes_subnet_pool="172.31.0.0/28", hermes_subnet_prefix=28)
    await _create(sandboxes, "b" * 32)

    with pytest.raises(HermesSandboxError, match="hermes_subnet_pool_exhausted"):
        await _create(sandboxes, "c" * 32)
    assert resource_name("c" * 32) not in daemon.container_map


@pytest.mark.asyncio
async def test_creating_again_returns_the_same_sandbox_but_never_another_owners(runtime) -> None:
    sandboxes, _ = runtime
    first, _ = await _create(sandboxes)
    again, created = await _create(sandboxes)

    assert again == first and created == "existing"
    with pytest.raises(HermesSandboxError, match="owner_mismatch"):
        await sandboxes.create(session_id=SESSION, org_id="org-2", conversation_id="conv-1", token=TOKEN, model="m")


@pytest.mark.asyncio
async def test_a_restarted_executor_adopts_live_sandboxes(runtime) -> None:
    sandboxes, daemon = runtime
    await _create(sandboxes)
    fresh = DockerHermesSandboxes(Settings(hermes_enabled=True))
    fresh._docker = daemon  # type: ignore[assignment]

    adopted = await fresh.adopt()

    sandbox = fresh.get(SESSION)
    assert adopted == 1
    assert (sandbox.org_id, sandbox.conversation_id) == ("org-1", "conv-1")
    assert not daemon.container_map[resource_name(SESSION)].deleted


@pytest.mark.asyncio
async def test_reconcile_reconnects_a_recreated_guard(runtime) -> None:
    sandboxes, daemon = runtime
    await _create(sandboxes)
    daemon.network_map[resource_name(SESSION)].members.clear()

    await sandboxes.reconcile()

    assert daemon.network_map[resource_name(SESSION)].members


@pytest.mark.asyncio
async def test_reaper_removes_expired_sandboxes_and_old_leftovers(runtime) -> None:
    sandboxes, daemon = runtime
    await _create(sandboxes)
    sandbox = sandboxes.get(SESSION)
    sandboxes._sandboxes[SESSION] = type(sandbox)(**{**sandbox.__dict__, "last_active": time.time() - 4000})
    old = str(int(time.time() - 4000))
    leftover = resource_name("d" * 32)
    daemon.network_map[leftover] = FakeNetwork(daemon, leftover, {"Labels": {LABEL: "1", CREATED_LABEL: old}})
    daemon.volume_map[leftover] = {"Labels": {LABEL: "1", CREATED_LABEL: old}}
    recent = resource_name("e" * 32)
    daemon.volume_map[recent] = {"Labels": {LABEL: "1", CREATED_LABEL: str(int(time.time()))}}

    reaped = await sandboxes.reap()

    assert reaped == 1
    assert daemon.container_map[resource_name(SESSION)].deleted
    assert resource_name(SESSION) not in daemon.network_map and resource_name(SESSION) not in daemon.volume_map
    assert leftover not in daemon.network_map and leftover not in daemon.volume_map
    assert recent in daemon.volume_map
    with pytest.raises(HermesSandboxError):
        sandboxes.get(SESSION)


@pytest.mark.asyncio
async def test_old_docker_is_refused(runtime) -> None:
    sandboxes, daemon = runtime
    daemon.api_version = "1.47"

    with pytest.raises(HermesSandboxError, match="docker_too_old"):
        await sandboxes.ready()


def test_relay_lines_are_bounded_json_objects() -> None:
    lines, rest = bounded_json_lines(
        b'{"type":"event","event":{}}\nnot json\n[1]\n{"no":"type"}\n' + b'{"type":"x","v":"' + b"a" * 100 + b'"}\n{"type":"part',
        64,
    )

    assert lines == [{"type": "event", "event": {}}]
    assert rest == b'{"type":"part'
    assert bounded_json_lines(b"x" * 100, 64) == ([], b"")


def test_routes_are_absent_while_hermes_is_off_and_served_on_kubernetes(monkeypatch) -> None:
    from src.main import app

    client = TestClient(app)
    monkeypatch.setattr(hermes_routes, "settings", Settings(hermes_enabled=False))
    assert client.get(f"/hermes/sandboxes/{SESSION}").status_code == 404
    monkeypatch.setattr(hermes_routes, "settings", Settings(hermes_enabled=True, runtime="kubernetes"))
    # No longer refused: the runtime answers (the sandbox does not exist).
    assert client.get(f"/hermes/sandboxes/{SESSION}").status_code == 404


def test_the_sandboxes_follow_the_configured_runtime() -> None:
    from src.hermes_kubernetes import KubernetesHermesSandboxes

    assert isinstance(hermes_routes.create_hermes_sandboxes(Settings(runtime="docker")), DockerHermesSandboxes)
    assert isinstance(hermes_routes.create_hermes_sandboxes(Settings(runtime="kubernetes")), KubernetesHermesSandboxes)


def test_create_request_validates_the_session_id() -> None:
    from src.main import app

    client = TestClient(app)
    response = client.post(
        "/hermes/sandboxes",
        json={"session_id": "../etc", "org_id": "o", "conversation_id": "c", "token": TOKEN, "model": "m"},
    )
    assert response.status_code == 422
    assert SESSION_LABEL


@pytest.mark.asyncio
async def test_an_unadopted_live_sandbox_is_never_reaped_as_a_leftover(runtime) -> None:
    sandboxes, daemon = runtime
    await _create(sandboxes)
    name = resource_name(SESSION)
    old = str(int(time.time() - 4000))
    daemon.container_map[name]._container["Labels"][CREATED_LABEL] = old
    daemon.network_map[name].config["Labels"][CREATED_LABEL] = old
    daemon.volume_map[name]["Labels"][CREATED_LABEL] = old
    fresh = DockerHermesSandboxes(Settings(hermes_enabled=True))
    fresh._docker = daemon  # type: ignore[assignment]

    await fresh._reap_leftovers(time.time())

    assert not daemon.container_map[name].deleted
    assert name in daemon.network_map and name in daemon.volume_map


@pytest.mark.asyncio
async def test_creation_is_refused_until_the_daemon_passes_the_checks(monkeypatch) -> None:
    sandboxes = DockerHermesSandboxes(Settings(hermes_enabled=True))
    daemon = FakeDocker()
    daemon.api_version = "1.47"
    sandboxes._docker = daemon  # type: ignore[assignment]

    with pytest.raises(HermesSandboxError, match="docker_too_old"):
        await _create(sandboxes)
    assert daemon.network_map == {} and daemon.volume_map == {}
    del daemon.container_map["aurum-ai-hermes-egress-guard"]
    daemon.api_version = "1.56"
    with pytest.raises(HermesSandboxError, match="guard_missing"):
        await _create(sandboxes)


def test_a_run_request_may_carry_an_agents_instructions_and_nothing_else_unknown() -> None:
    from pydantic import ValidationError

    from src.hermes_routes import RunRequest

    request = RunRequest(key="k", input="i", session_id="c", agent_instructions="Be the analyst")
    assert request.model_dump(exclude_none=True)["agent_instructions"] == "Be the analyst"
    with pytest.raises(ValidationError):
        RunRequest(key="k", input="i", session_id="c", unknown="x")
    with pytest.raises(ValidationError):
        RunRequest(key="k", input="i", session_id="c", agent_instructions="x" * 50_001)


# Variants of the sandbox image, chosen per session -------------------------

STANDARD_IMAGE = "aurum-ai-hermes-sandbox:latest"
MINIMAL_IMAGE = "aurum-ai-hermes-sandbox-minimal:latest"


async def _create_variant(sandboxes: DockerHermesSandboxes, variant: str | None, session: str = SESSION) -> Any:
    return await sandboxes.create(
        session_id=session, org_id="org-1", conversation_id="conv-1", token=TOKEN, model="m", variant=variant
    )


def _both_images(sandboxes: DockerHermesSandboxes) -> None:
    sandboxes._settings = Settings(hermes_enabled=True, hermes_sandbox_minimal_image=MINIMAL_IMAGE)


@pytest.mark.asyncio
async def test_a_sandbox_without_a_requested_variant_runs_the_operators_image(runtime) -> None:
    sandboxes, daemon = runtime
    sandbox, _ = await _create_variant(sandboxes, None)

    container = daemon.container_map[resource_name(SESSION)]
    assert sandbox.variant == "standard"
    assert container.config["Image"] == STANDARD_IMAGE
    assert container.config["Labels"]["aurum-ai.hermes-variant"] == "standard"


@pytest.mark.asyncio
async def test_the_minimal_variant_runs_its_own_image_and_tells_hermes_what_it_holds(runtime) -> None:
    from src.hermes_runtime import MINIMAL_SANDBOX_INSTRUCTIONS

    sandboxes, daemon = runtime
    _both_images(sandboxes)
    sandbox, _ = await _create_variant(sandboxes, "minimal")

    container = daemon.container_map[resource_name(SESSION)]
    assert sandbox.variant == "minimal"
    assert container.config["Image"] == MINIMAL_IMAGE
    assert container.config["Labels"]["aurum-ai.hermes-variant"] == "minimal"
    [(_, archive)] = container.archives
    config = json.loads(_files(archive)[".hermes/config.yaml"])  # type: ignore[arg-type]
    assert config["agent"]["system_prompt"] == MINIMAL_SANDBOX_INSTRUCTIONS


@pytest.mark.asyncio
async def test_the_standard_variant_stays_standard_beside_a_minimal_image(runtime) -> None:
    from src.hermes_runtime import SANDBOX_INSTRUCTIONS

    sandboxes, daemon = runtime
    _both_images(sandboxes)
    await _create_variant(sandboxes, "standard")

    container = daemon.container_map[resource_name(SESSION)]
    assert container.config["Image"] == STANDARD_IMAGE
    [(_, archive)] = container.archives
    config = json.loads(_files(archive)[".hermes/config.yaml"])  # type: ignore[arg-type]
    assert config["agent"]["system_prompt"] == SANDBOX_INSTRUCTIONS


@pytest.mark.asyncio
async def test_a_variant_the_operator_did_not_enable_is_refused_before_anything_is_created(runtime) -> None:
    sandboxes, daemon = runtime
    with pytest.raises(HermesSandboxError, match="hermes_sandbox_variant_unavailable"):
        await _create_variant(sandboxes, "minimal")

    # With only the minimal image, the standard variant is just as absent.
    sandboxes._settings = Settings(hermes_enabled=True, hermes_sandbox_profile="minimal", hermes_sandbox_image=MINIMAL_IMAGE)
    with pytest.raises(HermesSandboxError, match="hermes_sandbox_variant_unavailable"):
        await _create_variant(sandboxes, "standard")
    assert resource_name(SESSION) not in daemon.container_map and not daemon.network_map and not daemon.volume_map


@pytest.mark.asyncio
async def test_a_sandbox_of_another_variant_is_replaced_never_given_a_new_image(runtime) -> None:
    sandboxes, daemon = runtime
    _both_images(sandboxes)
    first, _ = await _create_variant(sandboxes, "standard")
    old = daemon.container_map[resource_name(SESSION)]

    same, outcome = await _create_variant(sandboxes, "standard")
    assert (same, outcome) == (first, "existing")
    again, outcome = await _create_variant(sandboxes, "minimal")

    assert outcome != "existing" and again.variant == "minimal"
    assert old.deleted
    assert daemon.container_map[resource_name(SESSION)].config["Image"] == MINIMAL_IMAGE


@pytest.mark.asyncio
async def test_an_adopted_sandbox_keeps_its_variant_and_an_old_one_takes_the_operators_profile(runtime) -> None:
    sandboxes, daemon = runtime
    _both_images(sandboxes)
    await _create_variant(sandboxes, "minimal")
    await _create_variant(sandboxes, "standard", session="b" * 32)
    # A sandbox that predates the variants has no variant label.
    del daemon.container_map[resource_name("b" * 32)].config["Labels"]["aurum-ai.hermes-variant"]
    fresh = DockerHermesSandboxes(Settings(hermes_enabled=True, hermes_sandbox_minimal_image=MINIMAL_IMAGE))
    fresh._docker = daemon  # type: ignore[assignment]

    await fresh.adopt()

    assert fresh.get(SESSION).variant == "minimal"
    assert fresh.get("b" * 32).variant == "standard"


def test_the_create_request_takes_only_the_two_variants() -> None:
    from src.hermes_routes import CreateSandboxRequest

    base = {"session_id": SESSION, "org_id": "o", "conversation_id": "c", "token": TOKEN, "model": "m"}
    assert CreateSandboxRequest(**base).variant is None
    assert CreateSandboxRequest(**base, variant="minimal").variant == "minimal"
    with pytest.raises(ValueError):
        CreateSandboxRequest(**base, variant="privileged")
