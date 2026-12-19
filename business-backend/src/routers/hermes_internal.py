"""Runner-only management of Hermes sessions (docs/HERMES_AGENT.md).

Only a runner session token can act, and only for its own conversation. Opening
a session and binding it to a turn need the operator switch and both Hermes
capabilities; unbinding and closing need neither, so revocation always works,
also after Hermes is switched off. A Hermes token cannot reach these
routes: get_current_user_or_session rejects it before any handler runs.
"""

from typing import Any, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo, get_current_user_or_session
from src.core.authorization_dependencies import authorization_subject
from src.core.authorization_types import AuthorizationSubject
from src.core.dependencies import get_service_db_session
from src.core.hermes_auth import require_hermes_enabled
from src.schemas.hermes import HermesSessionTokenResponse
from src.services.hermes_access import (
    HermesAccessDenied,
    active_hermes_turn,
    require_hermes_capabilities,
)
from src.models.hermes_session import HermesSession
from src.services.hermes_agent_settings import agent_settings_of_session
from src.services.hermes_sandbox import SandboxVariant, effective_sandbox_variant, offered_sandbox_variants
from src.services import file_uploads, hermes_files, hermes_memory, hermes_skill_drafts, hermes_skills, tool_details
from src.services.object_storage import object_storage
from src.services.conversation_files import MAX_FILE_BYTES
from src.services.session_manager import session_manager
from src.services.hermes_sessions import (
    HermesSessionError,
    bind_turn,
    close_session,
    current_session,
    open_session,
    unbind_turn,
)

router = APIRouter()

_STATUS = {
    "hermes_session_not_found": status.HTTP_404_NOT_FOUND,
    "hermes_session_closed": status.HTTP_409_CONFLICT,
    "hermes_session_conflict": status.HTTP_409_CONFLICT,
    "hermes_correlation_invalid": status.HTTP_422_UNPROCESSABLE_CONTENT,
}


class BindTurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    turn_id: UUID = Field(alias="turnId")
    # The registered execution acting in the turn; its platform tool calls
    # over the MCP bridge are operations of this execution.
    execution_id: UUID = Field(alias="executionId")
    workflow_run_id: UUID | None = Field(default=None, alias="workflowRunId")
    workflow_phase: Literal["supervisor_prepare", "node", "supervisor_synthesize"] | None = Field(
        default=None, alias="workflowPhase"
    )
    workflow_node_key: str | None = Field(
        default=None, alias="workflowNodeKey", pattern=r"^[a-z][a-z0-9_-]{0,63}$"
    )


class MemoryView(BaseModel):
    content: str
    version: int


class MemoryWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: Literal["memory", "user"]
    # What the sandbox wrote; cut to Hermes's limit when stored.
    content: str = Field(max_length=64_000)
    base_version: int = Field(alias="baseVersion", ge=0)


class SkillDraftFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=200)
    content: str = Field(max_length=hermes_skill_drafts.MAX_FILE_BYTES)


class SkillDraftSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The skill's directory under Hermes's skills; checked again when drafted.
    path: str = Field(min_length=1, max_length=200)
    files: list[SkillDraftFile] = Field(min_length=1, max_length=hermes_skill_drafts.MAX_FILES)


def _runner(user: UserInfo) -> tuple[AuthorizationSubject, UUID]:
    if user.raw_claims.get("type") != "session":
        raise HTTPException(status_code=403, detail="Only runner session tokens are allowed")
    if user.participant_in is not None:
        # Hermes keeps its owner's memory and workspace: a runner that works for a
        # participant never opens or reaches a session.
        raise HTTPException(status_code=403, detail="Hermes Agent is not for participants")
    return authorization_subject(user), UUID(str(user.raw_claims["conversation_id"]))


def _fail(exc: HermesAccessDenied | HermesSessionError) -> NoReturn:
    code = exc.code
    raise HTTPException(
        status_code=_STATUS.get(code, status.HTTP_403_FORBIDDEN), detail={"code": code}
    ) from None


async def _sandbox_variant(
    session: AsyncSession, subject: AuthorizationSubject, row: HermesSession
) -> SandboxVariant:
    """The variant the user may have now: the agent's can only lower the organization's."""
    try:
        agent = await agent_settings_of_session(session, subject, row)
    except HermesAccessDenied:
        # A gone or archived agent stops its session's calls (they are refused one by
        # one); the session itself still opens, in the narrowest sandbox on offer.
        return offered_sandbox_variants()[0]
    return await effective_sandbox_variant(session, subject, agent.sandbox_variant if agent else None)


@router.post(
    "/hermes/sessions",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_hermes_enabled)],
)
async def open_hermes_session(
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> HermesSessionTokenResponse:
    subject, conversation_id = _runner(user)
    try:
        await require_hermes_capabilities(session, subject)
        row, issued = await open_session(
            session,
            subject,
            conversation_id,
            generation=session.info["conversation_fence"][2],
        )
        variant = await _sandbox_variant(session, subject, row)
    except (HermesAccessDenied, HermesSessionError) as exc:
        _fail(exc)
    await session.commit()
    return HermesSessionTokenResponse(
        token=issued.token,
        sessionId=str(row.id),
        expiresAt=issued.expires_at.isoformat(),
        sandboxVariant=variant,
    )


class CurrentSessionResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    session_id: str = Field(serialization_alias="sessionId")
    expires_at: str = Field(serialization_alias="expiresAt")
    sandbox_variant: Literal["standard", "minimal"] = Field(serialization_alias="sandboxVariant")


@router.get("/hermes/sessions/current", dependencies=[Depends(require_hermes_enabled)])
async def current_hermes_session(
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> CurrentSessionResponse:
    """The open session, without rotating its token; 404 when there is none."""
    subject, conversation_id = _runner(user)
    row = await current_session(session, subject, conversation_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "hermes_session_not_found"})
    try:
        variant = await _sandbox_variant(session, subject, row)
    except HermesAccessDenied as exc:
        _fail(exc)
    return CurrentSessionResponse(
        session_id=str(row.id), expires_at=row.expires_at.isoformat(), sandbox_variant=variant
    )


@router.post("/hermes/turns/{turn_id}/touch", status_code=status.HTTP_204_NO_CONTENT)
async def touch_hermes_turn(
    turn_id: UUID,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> Response:
    """Keep the runner of a long Hermes turn: refresh its idle time and, when
    stale, its token, as a chat request does. Only for the conversation's
    active turn."""
    subject, conversation_id = _runner(user)
    try:
        turn = await active_hermes_turn(session, subject, conversation_id)
    except HermesAccessDenied as exc:
        _fail(exc)
    if turn.id != turn_id:
        _fail(HermesAccessDenied("hermes_turn_inactive"))
    await session.commit()
    await session_manager.get_or_create(
        str(conversation_id),
        user.user_id,
        user.org_id,
        generation=int(user.raw_claims.get("generation", 1)),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/hermes/sessions/{session_id}/turn",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_hermes_enabled)],
)
async def bind_hermes_turn(
    session_id: UUID,
    data: BindTurnRequest,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> Response:
    subject, conversation_id = _runner(user)
    try:
        await require_hermes_capabilities(session, subject)
        await bind_turn(
            session,
            subject,
            conversation_id,
            session_id,
            turn_id=data.turn_id,
            execution_id=data.execution_id,
            workflow_run_id=data.workflow_run_id,
            workflow_phase=data.workflow_phase,
            workflow_node_key=data.workflow_node_key,
        )
    except (HermesAccessDenied, HermesSessionError) as exc:
        _fail(exc)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/hermes/sessions/{session_id}/turn", status_code=status.HTTP_204_NO_CONTENT)
async def unbind_hermes_turn(
    session_id: UUID,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> Response:
    subject, conversation_id = _runner(user)
    try:
        await unbind_turn(session, subject, conversation_id, session_id)
    except HermesSessionError as exc:
        _fail(exc)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/hermes/sessions/{session_id}/close", status_code=status.HTTP_204_NO_CONTENT)
async def close_hermes_session(
    session_id: UUID,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> Response:
    subject, conversation_id = _runner(user)
    try:
        await close_session(session, subject, conversation_id, session_id)
    except HermesSessionError as exc:
        _fail(exc)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


_FILE_STATUS = {
    "file_operation_not_found": status.HTTP_404_NOT_FOUND,
    "hermes_turn_inactive": status.HTTP_409_CONFLICT,
    "file_too_large": status.HTTP_413_CONTENT_TOO_LARGE,
}


@router.post("/hermes/files/{operation_id}", dependencies=[Depends(require_hermes_enabled)])
async def upload_hermes_file(
    operation_id: UUID,
    request: Request,
    path: str = Query(min_length=1, max_length=1024),
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> dict[str, Any]:
    """The bytes of a file Hermes attaches, from tool-worker's file workflow,
    for an open operation of this conversation's active turn."""
    subject, conversation_id = _runner(user)
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_FILE_BYTES:
            raise HTTPException(status_code=413, detail={"code": "file_too_large"})
        chunks.append(chunk)
    try:
        return await hermes_files.store_upload(
            session, subject.org_id, conversation_id, operation_id, path, b"".join(chunks)
        )
    except hermes_files.FileToolError as exc:
        raise HTTPException(
            status_code=_FILE_STATUS.get(exc.code, status.HTTP_422_UNPROCESSABLE_CONTENT),
            detail={"code": exc.code},
        ) from None


@router.get("/hermes/inputs", dependencies=[Depends(require_hermes_enabled)])
async def hermes_inputs_for_turn(
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> dict[str, Any]:
    """The files the user gave the conversation, as its sandbox holds them."""
    subject = await _turn_owner(user, session)
    _, conversation_id = _runner(user)
    return {"inputs": await file_uploads.workspace_inputs(session, subject.org_id, conversation_id)}


@router.get("/hermes/inputs/{file_id}/content", dependencies=[Depends(require_hermes_enabled)])
async def hermes_input_content(
    file_id: UUID,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> Response:
    """One of those files' bytes, for tool-worker to put into the sandbox."""
    subject = await _turn_owner(user, session)
    _, conversation_id = _runner(user)
    key = await file_uploads.claimed_upload_key(session, subject.org_id, conversation_id, file_id)
    if key is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "hermes_input_not_found"})
    return Response(content=await object_storage.get_bytes(key), media_type="application/octet-stream")


async def _turn_owner(user: UserInfo, session: AsyncSession) -> AuthorizationSubject:
    """The token's user, while a Hermes turn of its conversation is active."""
    subject, conversation_id = _runner(user)
    try:
        await require_hermes_capabilities(session, subject)
        await active_hermes_turn(session, subject, conversation_id)
    except HermesAccessDenied as exc:
        _fail(exc)
    return subject


_CALL_ID = r"^[A-Za-z0-9_.:-]{1,128}$"


class ToolDetailRequest(BaseModel):
    """What the worker saw of one call. Who sent the turn is the token's; the body names no one."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    tool: str = Field(min_length=1, max_length=64)
    status: Literal["running", "completed", "failed"]
    duration_ms: int | None = Field(default=None, ge=0, le=86_400_000, alias="durationMs")
    arguments: str | None = Field(default=None, max_length=65_536)
    output: str | None = Field(default=None, max_length=262_144)


async def _detail_turn(user: UserInfo, session: AsyncSession, turn_id: UUID) -> tuple[AuthorizationSubject, UUID]:
    """The token's user and conversation, while the path's turn is the conversation's active one."""
    subject, conversation_id = _runner(user)
    try:
        turn = await active_hermes_turn(session, subject, conversation_id)
    except HermesAccessDenied as exc:
        _fail(exc)
    if turn.id != turn_id:
        _fail(HermesAccessDenied("hermes_turn_inactive"))
    return subject, conversation_id


@router.put(
    "/hermes/turns/{turn_id}/tool-details/{call_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_hermes_enabled)],
)
async def put_hermes_tool_detail(
    turn_id: UUID,
    data: ToolDetailRequest,
    call_id: str = Path(pattern=_CALL_ID),
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> Response:
    """The details of one call of the active turn, for the turn's sender to open."""
    subject, conversation_id = await _detail_turn(user, session, turn_id)
    try:
        await tool_details.store(
            session, subject.org_id, subject.user_id, conversation_id, turn_id, call_id,
            tool_details.ToolDetailWrite(data.tool, data.status, data.duration_ms, data.arguments, data.output),
        )
    except tool_details.ToolDetailError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": exc.code}) from None
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/hermes/turns/{turn_id}/tool-details",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_hermes_enabled)],
)
async def clear_hermes_tool_details(
    turn_id: UUID,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> Response:
    """Everything an earlier attempt of the active turn wrote."""
    subject, _ = await _detail_turn(user, session, turn_id)
    await tool_details.clear(session, subject.org_id, turn_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/hermes/memory", dependencies=[Depends(require_hermes_enabled)])
async def hermes_memory_for_turn(
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> dict[str, MemoryView]:
    """The conversation owner's memory, to write into the sandbox for the turn."""
    subject = await _turn_owner(user, session)
    memory = await hermes_memory.read(session, subject.org_id, subject.user_id)
    return {kind: MemoryView(content=item.content, version=item.version) for kind, item in memory.items()}


@router.put("/hermes/memory", dependencies=[Depends(require_hermes_enabled)])
async def store_hermes_memory(
    data: MemoryWrite,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> MemoryView:
    """What the turn left in the sandbox; refused when the memory changed since
    it was written there (another conversation's turn, or the user cleared it)."""
    subject = await _turn_owner(user, session)
    try:
        version = await hermes_memory.write(
            session, subject.org_id, subject.user_id, data.kind, data.content, data.base_version
        )
    except hermes_memory.MemoryConflict:
        await session.rollback()
        raise HTTPException(status_code=409, detail={"code": "hermes_memory_conflict"}) from None
    await session.commit()
    return MemoryView(content=hermes_memory.bounded(data.kind, data.content), version=version)


@router.put("/hermes/skill-drafts", dependencies=[Depends(require_hermes_enabled)])
async def submit_hermes_skill_draft(
    data: SkillDraftSubmit,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> dict[str, str]:
    """A skill the turn left in the sandbox beyond the bundled ones, drafted
    for the conversation owner until an administrator decides on it."""
    subject = await _turn_owner(user, session)
    try:
        outcome = await hermes_skill_drafts.submit(
            session,
            subject.org_id,
            subject.user_id,
            data.path,
            [hermes_skill_drafts.DraftFile(item.path, item.content) for item in data.files],
        )
    except hermes_skill_drafts.DraftError as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail={"code": exc.code}) from None
    await session.commit()
    return {"outcome": outcome}


@router.get("/hermes/platform-skills", dependencies=[Depends(require_hermes_enabled)])
async def hermes_platform_skills_for_turn(
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> dict[str, list[dict[str, Any]]]:
    """The conversation owner's code skills, to hydrate into the sandbox for the turn."""
    subject, conversation_id = _runner(user)
    try:
        await require_hermes_capabilities(session, subject)
        turn = await active_hermes_turn(session, subject, conversation_id)
        row = await current_session(session, subject, conversation_id)
        if row is None or row.active_turn_id != turn.id or row.active_execution_id is None:
            raise HermesAccessDenied("hermes_turn_inactive")
        agent = await agent_settings_of_session(session, subject, row)
    except HermesAccessDenied as exc:
        _fail(exc)
    allowed = frozenset(agent.skill_ids) if agent is not None and agent.skills_scope == "selected" else None
    return {"skills": await hermes_skills.platform_code_skills(session, subject, allowed)}
