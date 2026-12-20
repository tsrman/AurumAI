from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

SLUG_PATTERN = r"^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$"


class ProviderSchema(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class ProviderCreate(ProviderSchema):
    slug: str = Field(pattern=SLUG_PATTERN)
    name: str = Field(min_length=1, max_length=120)
    base_url: str = Field(min_length=1, max_length=512)
    api_key: str | None = Field(default=None, max_length=2048)


class ProviderUpdate(ProviderSchema):
    """`apiKey` left out keeps the key; `null` removes it."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    base_url: str | None = Field(default=None, min_length=1, max_length=512)
    api_key: str | None = Field(default=None, max_length=2048)
    enabled: bool | None = None


class ProviderResponse(ProviderSchema):
    id: UUID
    slug: str
    name: str
    base_url: str
    has_api_key: bool
    enabled: bool
    created_at: datetime | None = None


class ProviderCheckResponse(ProviderSchema):
    status: Literal["available", "unavailable"]
    models: int


class ModelSettingsUpdate(ProviderSchema):
    """A field left out keeps its value; `null` clears it."""

    display_name: str | None = Field(default=None, max_length=120)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, ge=0, le=1)
    max_tokens: int | None = Field(default=None, ge=1, le=2_000_000)
    reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = None
    system_prompt: str | None = Field(default=None, max_length=20000)
    hidden: bool | None = None


class ModelSettingsResponse(ProviderSchema):
    model_id: str
    display_name: str | None
    temperature: float | None
    top_p: float | None
    max_tokens: int | None
    reasoning_effort: str | None
    system_prompt: str | None
    hidden: bool
