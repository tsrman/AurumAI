"""stop.sh stops the stack together with the runners Compose does not manage."""

import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "stop.sh"

FAKE_DOCKER = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_LOG"
case "$*" in
  "compose ps --all --quiet backend") printf '%s' "${FAKE_BACKEND:-}" ;;
  "inspect "*) printf 'SECRET=do-not-print\nAPP_DOCKER_NETWORK=%s\n' "${FAKE_NETWORK:-}" ;;
  "compose ps --quiet --status running postgres") printf '%s' "${FAKE_POSTGRES:-}" ;;
  "compose exec "*) [[ -z "${FAKE_QUERY_FAILS:-}" ]] || exit 1; echo "${FAKE_WAITS:-0}" ;;
  "ps "*) printf '%s' "${FAKE_RUNNERS:-}" ;;
  "rm "*) [[ -z "${FAKE_RM_FAILS:-}" ]] || exit 1 ;;
esac
"""


def run_stop(tmp_path: Path, *args: str, **fake: str):
    """Run a copy of stop.sh against a recording `docker`."""
    work = tmp_path / "repo"
    work.mkdir(exist_ok=True)
    (work / "stop.sh").write_bytes(SCRIPT.read_bytes())
    if env_file := fake.pop("dotenv", None):
        (work / ".env").write_text(env_file)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "docker.log"
    log.write_text("")
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_LOG": str(log)}
    env.update(fake)
    result = subprocess.run(
        ["bash", str(work / "stop.sh"), *args],
        capture_output=True, text=True, env=env, cwd=tmp_path, timeout=30,
    )
    return result, log.read_text().splitlines()


def changes(calls: list[str]) -> list[str]:
    return [c for c in calls if c.startswith(("compose stop", "rm ", "compose down"))]


def test_script_is_executable_and_published():
    assert os.access(SCRIPT, os.X_OK)
    assert '"stop.sh"' in (ROOT / "release/oss-manifest.json").read_text()


def test_stops_backend_then_removes_this_networks_runners_then_brings_down(tmp_path):
    result, calls = run_stop(
        tmp_path, "-v", "--timeout", "5",
        FAKE_BACKEND="abc", FAKE_NETWORK="mine_runner-net", FAKE_RUNNERS="r1\nr2\n",
        FAKE_POSTGRES="pg",
    )
    assert result.returncode == 0, result.stderr
    assert changes(calls) == [
        "compose stop backend",
        "rm --force r1 r2",
        "compose down -v --timeout 5",
    ]
    listing = next(c for c in calls if c.startswith("ps "))
    assert "--all" in listing
    assert "--filter label=aurum-ai.component=conversation-runner" in listing
    assert "--filter network=mine_runner-net" in listing
    assert "do-not-print" not in result.stdout + result.stderr


@pytest.mark.parametrize(
    ("fake", "network"),
    [
        ({}, "aurum-ai_runner-net"),
        ({"dotenv": 'RUNNER_DOCKER_NETWORK="from-file"\n'}, "from-file"),
        ({"dotenv": "RUNNER_DOCKER_NETWORK=from-file\n", "RUNNER_DOCKER_NETWORK": "from-env"}, "from-env"),
    ],
)
def test_network_without_a_backend_container_follows_compose(tmp_path, fake, network):
    result, calls = run_stop(tmp_path, **fake)
    assert result.returncode == 0, result.stderr
    assert any(c.startswith("ps ") and c.endswith(f"network={network}") for c in calls)


def test_nothing_is_removed_when_there_are_no_runners(tmp_path):
    result, calls = run_stop(tmp_path)
    assert result.returncode == 0, result.stderr
    assert changes(calls) == ["compose stop backend", "compose down"]


@pytest.mark.parametrize("fake", [{"FAKE_WAITS": "2"}, {"FAKE_QUERY_FAILS": "1"}])
def test_a_waiting_or_unknown_question_changes_nothing(tmp_path, fake):
    result, calls = run_stop(tmp_path, FAKE_POSTGRES="pg", FAKE_RUNNERS="r1\n", **fake)
    assert result.returncode == 1
    assert "--force" in result.stderr
    assert changes(calls) == []


def test_runners_without_a_running_database_are_kept(tmp_path):
    result, calls = run_stop(tmp_path, FAKE_RUNNERS="r1\n")
    assert result.returncode == 1
    assert "--force" in result.stderr
    assert changes(calls) == []


def test_force_removes_runners_without_a_database(tmp_path):
    result, calls = run_stop(tmp_path, "--force", FAKE_RUNNERS="r1\n")
    assert result.returncode == 0, result.stderr
    assert changes(calls) == ["compose stop backend", "rm --force r1", "compose down"]


def test_force_skips_the_question_check(tmp_path):
    result, calls = run_stop(tmp_path, "--force", FAKE_POSTGRES="pg", FAKE_WAITS="2")
    assert result.returncode == 0, result.stderr
    assert not any(c.startswith("compose exec") for c in calls)
    assert changes(calls)[-1] == "compose down"


def test_a_failed_removal_stops_before_down(tmp_path):
    result, calls = run_stop(tmp_path, "--force", FAKE_RUNNERS="r1\n", FAKE_RM_FAILS="1")
    assert result.returncode != 0
    assert "compose down" not in changes(calls)


@pytest.mark.parametrize(
    ("args", "code"),
    [(("--help",), 0), (("--dry-run",), 2), (("backend",), 2), (("--timeout",), 2)],
)
def test_help_and_unknown_arguments_touch_nothing(tmp_path, args, code):
    result, calls = run_stop(tmp_path, *args)
    assert result.returncode == code
    assert calls == []
