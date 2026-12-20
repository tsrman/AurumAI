"""The address of an LLM provider is checked on every use: it is typed in by an administrator."""

import pytest

from src.services.llm_provider_url import ProviderUrlRefused, check_provider_url


def resolver(mapping: dict[str, list[str]]):
    async def resolve(host: str) -> list[str]:
        return mapping[host]

    return resolve


PUBLIC = resolver({"api.example.com": ["93.184.216.34"]})


async def test_a_public_https_address_is_accepted() -> None:
    url = await check_provider_url(
        "https://api.example.com/v1/", resolve=PUBLIC, allow_http=False, allowed_hosts=()
    )
    assert url == "https://api.example.com/v1"


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.9", "169.254.169.254", "::1", "fd00::1", "0.0.0.0"],
)
async def test_internal_addresses_are_refused(address: str) -> None:
    with pytest.raises(ProviderUrlRefused):
        await check_provider_url(
            "https://llm.internal/v1",
            resolve=resolver({"llm.internal": [address]}),
            allow_http=False,
            allowed_hosts=(),
        )


async def test_one_internal_answer_among_public_ones_refuses() -> None:
    with pytest.raises(ProviderUrlRefused):
        await check_provider_url(
            "https://mixed.example/v1",
            resolve=resolver({"mixed.example": ["93.184.216.34", "10.0.0.1"]}),
            allow_http=False,
            allowed_hosts=(),
        )


async def test_a_listed_host_may_be_private() -> None:
    url = await check_provider_url(
        "http://vllm:8000/v1",
        resolve=resolver({"vllm": ["10.1.2.3"]}),
        allow_http=True,
        allowed_hosts=("vllm",),
    )
    assert url == "http://vllm:8000/v1"


async def test_plain_http_needs_the_operator_switch() -> None:
    with pytest.raises(ProviderUrlRefused):
        await check_provider_url(
            "http://api.example.com/v1", resolve=PUBLIC, allow_http=False, allowed_hosts=()
        )


@pytest.mark.parametrize(
    "url",
    ["ftp://api.example.com", "file:///etc/passwd", "https://user:pw@api.example.com/v1", "https:///v1", "api.example.com", "https://api.example.com/v1?x=1#f"],
)
async def test_malformed_or_credentialed_addresses_are_refused(url: str) -> None:
    with pytest.raises(ProviderUrlRefused):
        await check_provider_url(url, resolve=PUBLIC, allow_http=True, allowed_hosts=())


async def test_an_unresolvable_host_is_refused() -> None:
    async def nothing(host: str) -> list[str]:
        raise OSError("no such host")

    with pytest.raises(ProviderUrlRefused):
        await check_provider_url(
            "https://nope.example/v1", resolve=nothing, allow_http=False, allowed_hosts=()
        )
