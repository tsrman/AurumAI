"""The embedding and reranker services report healthy only once their model answers.

Infinity downloads the model on first start (many gigabytes) and listens only after loading it.
Without a healthcheck, `up --wait` returned long before search and indexing could work.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SERVICES = ("reranker", "rag-rerank")


def _service(name: str) -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"][name]


def test_model_services_probe_their_health_endpoint() -> None:
    for name in SERVICES:
        check = _service(name)["healthcheck"]
        command = " ".join(check["test"])
        assert check["test"][0] == "CMD", name
        assert "http://127.0.0.1:7997/health" in command, name


def test_the_first_model_download_is_not_counted_as_failure() -> None:
    """The start period covers a slow first download; failures inside it do not mark the
    service unhealthy, so a waiting `up --wait` does not give up while the model arrives."""
    for name in SERVICES:
        assert _service(name)["healthcheck"]["start_period"] == "60m", name


def test_the_startup_warm_up_benchmark_is_off_by_default() -> None:
    """Infinity's warm-up times batches of long inputs before listening: on a CPU it kept the
    service unavailable for about eleven minutes on every start, with the model already cached."""
    for name in SERVICES:
        environment = _service(name)["environment"]
        assert environment["INFINITY_MODEL_WARMUP"] == "${INFINITY_MODEL_WARMUP:-false}", name
