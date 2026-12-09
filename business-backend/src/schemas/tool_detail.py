"""What the sender of a turn may open of a tool call, never what anyone else may."""

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class ToolDetailSchema(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid", from_attributes=True)


class ToolDetailSummary(ToolDetailSchema):
    call_id: str
    tool: str
    status: str
    duration_ms: int | None = None


class ToolDetailView(ToolDetailSummary):
    arguments: str | None = None
    output: str | None = None
    arguments_truncated: bool = False
    output_truncated: bool = False
