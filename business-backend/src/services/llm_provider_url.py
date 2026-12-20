"""The outbound boundary of LLM providers.

The backend calls an address an administrator typed in, so it is checked each time it is
used, not only when saved: DNS can change after the save. Every address a host resolves to
must be public unless the operator listed the host.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Sequence
from urllib.parse import urlsplit

Resolver = Callable[[str], Awaitable[list[str]]]


class ProviderUrlRefused(Exception):
    """The provider address may not be called; `reason` is safe to show to an administrator."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


async def system_resolver(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def check_provider_url(
    url: str,
    *,
    resolve: Resolver = system_resolver,
    allow_http: bool,
    allowed_hosts: Sequence[str],
) -> str:
    """Return the normalized base URL, or raise `ProviderUrlRefused`."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ProviderUrlRefused("The address must start with https:// and name a host")
    if parts.scheme == "http" and not allow_http:
        raise ProviderUrlRefused("Plain http is not allowed by the operator")
    if parts.username or parts.password:
        raise ProviderUrlRefused("The address must not contain credentials")
    if parts.query or parts.fragment:
        raise ProviderUrlRefused("The address must not contain a query or fragment")
    host = parts.hostname.lower()
    try:
        addresses = await resolve(host)
    except OSError:
        raise ProviderUrlRefused("The host does not resolve") from None
    if not addresses:
        raise ProviderUrlRefused("The host does not resolve")
    listed = host in {h.strip().lower() for h in allowed_hosts if h.strip()}
    if not listed and not all(_public(address) for address in addresses):
        raise ProviderUrlRefused("The host resolves to a non-public address")
    port = f":{parts.port}" if parts.port else ""
    shown = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{shown}{port}{parts.path.rstrip('/')}"
