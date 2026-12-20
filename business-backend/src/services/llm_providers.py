"""LLM providers an organization manages in the Admin GUI, and the settings of its models.

The gateway from the environment is the default provider: it exists only when it has a key,
its models keep their bare ids, and it has no row. A model of an added provider is
``<slug>/<id at the provider>``. A model's settings (display name, parameters, system prompt,
hidden) are kept for models of either kind.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import settings
from src.core.logging import logger
from src.models.llm_provider import LlmModelSetting, LlmProvider
from src.services.llm_provider_secrets import SecretUnreadable, open_secret, seal_secret
from src.services.llm_provider_url import Resolver, check_provider_url, system_resolver
from src.services.model_catalog import (
    GatewayCatalogSnapshot,
    GatewayCatalogStatus,
    gateway_catalog_snapshot,
    is_chat_model,
)

PARAMETER_FIELDS = ("temperature", "top_p", "max_tokens", "reasoning_effort")
_UNSET: Any = object()


class ProviderError(Exception):
    def __init__(self, code: str, reason: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    """Where and how one request to a model goes."""

    model_id: str
    upstream_id: str
    base_url: str
    api_key: str
    provider_slug: str | None
    parameters: dict[str, Any] = field(default_factory=dict)
    system_prompt: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderStatus:
    slug: str | None
    name: str
    status: GatewayCatalogStatus


@dataclass(frozen=True, slots=True)
class OrganizationCatalog:
    snapshot: GatewayCatalogSnapshot
    providers: tuple[ProviderStatus, ...]


# ---- providers -------------------------------------------------------------------------


async def list_providers(session: AsyncSession, org_id: UUID) -> list[LlmProvider]:
    rows = await session.scalars(
        select(LlmProvider).where(LlmProvider.org_id == org_id).order_by(LlmProvider.created_at)
    )
    return list(rows)


async def _checked_url(url: str, resolve: Resolver) -> str:
    from src.services.llm_provider_url import ProviderUrlRefused

    try:
        return await check_provider_url(
            url,
            resolve=resolve,
            allow_http=settings.LLM_PROVIDER_ALLOW_HTTP,
            allowed_hosts=settings.llm_provider_allowed_hosts,
        )
    except ProviderUrlRefused as exc:
        raise ProviderError("provider_url_refused", exc.reason) from None


async def create_provider(
    session: AsyncSession,
    org_id: UUID,
    *,
    slug: str,
    name: str,
    base_url: str,
    api_key: str | None,
    resolve: Resolver = system_resolver,
) -> LlmProvider:
    if any(p.slug == slug for p in await list_providers(session, org_id)):
        raise ProviderError("provider_slug_taken")
    provider_id = uuid.uuid4()
    provider = LlmProvider(
        id=provider_id,
        org_id=org_id,
        slug=slug,
        name=name,
        base_url=await _checked_url(base_url, resolve),
        api_key_sealed=(
            seal_secret(api_key, org_id, provider_id, key=settings.SECRET_KEY) if api_key else None
        ),
        enabled=True,
    )
    session.add(provider)
    await session.flush()
    return provider


async def get_provider(session: AsyncSession, org_id: UUID, provider_id: UUID) -> LlmProvider:
    provider = await session.get(LlmProvider, provider_id)
    if provider is None or provider.org_id != org_id:
        raise ProviderError("provider_not_found")
    return provider


async def update_provider(
    session: AsyncSession,
    org_id: UUID,
    provider_id: UUID,
    *,
    name: str | None = None,
    base_url: str | None = None,
    api_key: str | None = _UNSET,
    enabled: bool | None = None,
    resolve: Resolver = system_resolver,
) -> LlmProvider:
    """`api_key=None` removes the key; leaving it out keeps the sealed one."""
    provider = await get_provider(session, org_id, provider_id)
    if name is not None:
        provider.name = name
    if base_url is not None:
        provider.base_url = await _checked_url(base_url, resolve)
    if api_key is not _UNSET:
        provider.api_key_sealed = (
            seal_secret(api_key, org_id, provider.id, key=settings.SECRET_KEY) if api_key else None
        )
    if enabled is not None:
        provider.enabled = enabled
    await session.flush()
    return provider


async def delete_provider(session: AsyncSession, org_id: UUID, provider_id: UUID) -> None:
    provider = await get_provider(session, org_id, provider_id)
    await session.delete(provider)
    await session.flush()


def provider_key(provider: LlmProvider) -> str:
    if not provider.api_key_sealed:
        return ""
    try:
        return open_secret(
            provider.api_key_sealed, provider.org_id, provider.id, key=settings.SECRET_KEY
        )
    except SecretUnreadable:
        logger.warning("llm_provider_key_unreadable", provider=str(provider.id))
        raise ProviderError("provider_key_unreadable") from None


# ---- model settings --------------------------------------------------------------------


async def model_settings(session: AsyncSession, org_id: UUID) -> dict[str, LlmModelSetting]:
    rows = await session.scalars(select(LlmModelSetting).where(LlmModelSetting.org_id == org_id))
    return {row.model_id: row for row in rows}


async def hidden_model_ids(session: AsyncSession, org_id: UUID) -> set[str]:
    rows = await session.scalars(
        select(LlmModelSetting.model_id).where(
            LlmModelSetting.org_id == org_id, LlmModelSetting.hidden.is_(True)
        )
    )
    return set(rows)


async def update_model_settings(
    session: AsyncSession, org_id: UUID, model_id: str, **changes: Any
) -> LlmModelSetting:
    """Set the given fields; `None` clears one, a field left out keeps its value."""
    allowed = {"display_name", "system_prompt", "hidden", *PARAMETER_FIELDS}
    unknown = set(changes) - allowed
    if unknown:
        raise ProviderError("model_setting_unknown_field", ", ".join(sorted(unknown)))
    row = await session.get(LlmModelSetting, (org_id, model_id))
    if row is None:
        row = LlmModelSetting(org_id=org_id, model_id=model_id, hidden=False)
        session.add(row)
    for key, value in changes.items():
        if key == "hidden":
            value = bool(value)
        elif isinstance(value, str) and key in ("display_name", "system_prompt"):
            value = value.strip() or None
        setattr(row, key, value)
    await session.flush()
    return row


# ---- resolving a model for a request ----------------------------------------------------


def _split(model_id: str, providers: list[LlmProvider]) -> tuple[LlmProvider | None, str]:
    for provider in providers:
        prefix = provider.slug + "/"
        if model_id.startswith(prefix) and len(model_id) > len(prefix):
            return provider, model_id[len(prefix) :]
    return None, model_id


async def resolve_model(session: AsyncSession, org_id: UUID, model_id: str) -> ResolvedModel:
    providers = [p for p in await list_providers(session, org_id) if p.enabled]
    provider, upstream_id = _split(model_id, providers)
    saved = (await model_settings(session, org_id)).get(model_id)
    if saved is not None and saved.hidden:
        raise ProviderError("model_hidden")
    parameters = (
        {k: getattr(saved, k) for k in PARAMETER_FIELDS if getattr(saved, k) is not None}
        if saved is not None
        else {}
    )
    prompt = saved.system_prompt if saved is not None else None
    if provider is not None:
        return ResolvedModel(
            model_id, upstream_id, provider.base_url, provider_key(provider), provider.slug,
            parameters, prompt,
        )
    if not settings.gateway_configured:
        raise ProviderError("no_provider_for_model")
    return ResolvedModel(
        model_id, model_id, settings.LLM_GATEWAY_URL, settings.GATEWAY_API_KEY, None,
        parameters, prompt,
    )


def apply_model_settings(request: dict[str, Any], resolved: ResolvedModel) -> dict[str, Any]:
    """The body for the provider: its model id, the model's parameters where the request set
    none, and the model's system prompt ahead of the conversation."""
    body = dict(request)
    body["model"] = resolved.upstream_id
    for key, value in resolved.parameters.items():
        if body.get(key) is None:
            body[key] = value
    if resolved.system_prompt:
        body["messages"] = [
            {"role": "system", "content": resolved.system_prompt},
            *list(body.get("messages") or []),
        ]
    return body


# ---- the organization's catalog ---------------------------------------------------------


async def provider_models(provider: LlmProvider, resolve: Resolver = system_resolver) -> list[dict[str, object]]:
    return await _provider_models(provider, resolve)


async def _provider_models(provider: LlmProvider, resolve: Resolver) -> list[dict[str, object]]:
    url = await _checked_url(provider.base_url, resolve)
    headers = {"Accept": "application/json"}
    key = provider_key(provider)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
        response = await client.get(f"{url}/models", headers=headers)
        response.raise_for_status()
        payload: Any = response.json()
    models = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(models, list):
        raise ValueError("not a model list")
    found = [m for m in models if isinstance(m, dict) and isinstance(m.get("id"), str)]
    return [m for m in found if is_chat_model(str(m["id"]))]


async def organization_catalog(
    session: AsyncSession,
    org_id: UUID,
    *,
    default_snapshot: GatewayCatalogSnapshot | None = None,
    include_hidden: bool = False,
    resolve: Resolver = system_resolver,
) -> OrganizationCatalog:
    """Models of the default provider and of the enabled providers, minus the hidden ones
    (an administrator's view keeps them, marked, so they can be shown again).

    A provider that cannot answer is reported and left out; the others stay. The status of
    the snapshot is AVAILABLE when any provider answered or none is configured.
    """
    settings_by_model = await model_settings(session, org_id)
    models: dict[str, dict[str, object]] = {}
    statuses: list[ProviderStatus] = []
    if default_snapshot is not None or settings.gateway_configured:
        snapshot = default_snapshot or await gateway_catalog_snapshot()
        statuses.append(ProviderStatus(None, "Default", snapshot.status))
        for model in snapshot.models:
            if isinstance(model, dict) and isinstance(model.get("id"), str):
                models.setdefault(str(model["id"]), {**model, "provider": None})
    for provider in await list_providers(session, org_id):
        if not provider.enabled:
            continue
        try:
            listed = await _provider_models(provider, resolve)
        except Exception:
            logger.warning("llm_provider_catalog_unavailable", provider=str(provider.id))
            statuses.append(ProviderStatus(provider.slug, provider.name, GatewayCatalogStatus.UNAVAILABLE))
            continue
        statuses.append(ProviderStatus(provider.slug, provider.name, GatewayCatalogStatus.AVAILABLE))
        for model in listed:
            platform_id = f"{provider.slug}/{model['id']}"
            models.setdefault(platform_id, {**model, "id": platform_id, "provider": provider.slug})
    entries: list[dict[str, object]] = []
    for model_id, model in models.items():
        saved = settings_by_model.get(model_id)
        hidden = saved is not None and saved.hidden
        if hidden and not include_hidden:
            continue
        entries.append(
            {
                **model,
                "display_name": saved.display_name if saved is not None else None,
                "hidden": hidden,
            }
        )
    if statuses and all(s.status is GatewayCatalogStatus.UNAVAILABLE for s in statuses):
        status = GatewayCatalogStatus.UNAVAILABLE
    elif not statuses and settings.DEBUG:
        status = GatewayCatalogStatus.MOCK
        entries = [{"id": i, "provider": None, "display_name": None} for i in ("gpt-4o-mini", "gpt-4o", "claude-3-5-sonnet")]
    else:
        status = GatewayCatalogStatus.AVAILABLE
    return OrganizationCatalog(GatewayCatalogSnapshot(status, tuple(entries)), tuple(statuses))


__all__ = [
    "OrganizationCatalog", "ProviderError", "ProviderStatus", "ResolvedModel",
    "apply_model_settings", "create_provider", "delete_provider", "get_provider",
    "hidden_model_ids", "list_providers", "provider_models", "model_settings", "organization_catalog",
    "resolve_model", "update_model_settings", "update_provider",
]
