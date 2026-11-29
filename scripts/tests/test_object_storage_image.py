"""The Compose files run the maintained community fork of MinIO (pgsty/silo), pinned.

MinIO ended community image distribution: `minio/minio` can no longer be pulled, so a fresh
installation could not start. The fork keeps the protocol, the on-disk data and the `MINIO_*`
variables, ships the client as `mc`, and installs the server as `silo` only.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
FILES = [
    "docker-compose.yml",
    "scripts/fixtures/data-lifecycle-compose.yml",
    "scripts/fixtures/hermes-egress-base.yml",
]
IMAGE = re.compile(r"^pgsty/silo:RELEASE\.\d{4}-\d\d-\d\dT\d\d-\d\d-\d\dZ@sha256:[0-9a-f]{64}$")


def _services(name: str) -> dict:
    return yaml.safe_load((ROOT / name).read_text())["services"]


def _object_storage(name: str) -> dict:
    return {key: value for key, value in _services(name).items() if key in ("minio", "minio-init")}


def test_every_object_storage_service_runs_the_pinned_fork() -> None:
    images = [service["image"] for name in FILES for service in _object_storage(name).values()]

    assert len(images) == 4
    assert all(IMAGE.match(image) for image in images), images
    assert len(set(images)) == 1, "one release everywhere"


def test_nothing_refers_to_the_withdrawn_upstream_image() -> None:
    for path in [*ROOT.glob("docker-compose*.yml"), *(ROOT / "scripts" / "fixtures").glob("*.yml")]:
        assert not re.search(r"image:\s*[\"']?(quay\.io/)?minio/", path.read_text()), path


def test_inline_start_scripts_use_the_server_binary_the_fork_installs() -> None:
    """There is no `minio` binary in the image; only the default entrypoint translates the name,
    and these scripts replace the entrypoint."""
    for name in FILES:
        for service in _object_storage(name).values():
            script = " ".join(map(str, service.get("entrypoint") or []))
            assert not re.search(r"(^|[\s;&|])minio\s+server\b", script), (name, script)
