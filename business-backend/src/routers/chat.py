from sqlalchemy import select
from pydantic import BaseModel
import asyncio
import json
import logging
import uuid
from collections.abc import AsyncGenerator
from typing import Any, Literal, Optional
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from pydantic import ValidationError
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio.client import Client
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy

from src.core.config import settings
from src.core.dependencies import get_org_db_session, get_service_db_session
from src.core.auth import get_current_user, get_current_user_or_session, UserInfo
from src.core.authorization_types import AuthorizationSubject
from src.core.authorization_dependencies import authorization_subject, require_capability
from src.core.capability_catalog import Capability
from src.core.events import event_bus
from src.core.exceptions import PlatformException
from src.core.langfuse_client import get_langfuse, sanitize_messages
from src.schemas.chat import (
    ChatCompletionMessage as ChatCompletionMessage,
    ChatCompletionRequest,
    ChatRequest,
    MessageScoreRequest,
    PersistConversationMessageRequest,
    PersistedImageClaims,
    PersistedWebSourceClaims,
    UploadedImageResponse,
)
from src.schemas.conversation import (
    AttachedFile,
    ConversationCreate,
    ConversationSpace,
    ConversationUpdate,
    ConversationResponse,
    MessageResponse,
    PersonName,
)
from src.routers.conversation_folders import refuse as refuse_folder
from src.schemas.conversation_folder import ConversationFolderAssignment
from src.schemas.common import ApiResponse, Meta, Pagination
from src.schemas.document import DocumentResponse
from src.core.temporal import get_temporal_client
from src.services.streaming import sse_event, create_streaming_response
from src.services.agent_authorization import (
    AgentDefinitionNotFound,
    AgentDependencyAccessDenied,
    ChatAgentTurn,
    agent_authorization_service,
)
from src.repositories.agent_definition_repository import agent_definition_repository
from src.services.chat_service import chat_service
from src.services.completion_stream import (
    parse_provider_usage,
    proxy_completion_events,
    quota_exceeded_exception,
)
from src.services.conversation_attachments import attach_file
from src.services.image_content import ImageContentError
from src.services.image_tools import organization_image_models, recent_conversation_images
from src.services.conversation_files import MAX_FILE_BYTES, FileRejected
from src.services.conversation_folders import FolderError, conversation_folder_service
from src.services.conversation_shares import conversation_share_service
from src.services.file_uploads import (
    FileUploadError,
    check_unclaimed_files,
    claim_files,
    delete_unclaimed_file,
    store_uploaded_file,
)
from src.services.image_uploads import (
    ImageUploadError,
    check_unclaimed_uploads,
    claim_uploads,
    delete_unclaimed_upload,
    select_vision_images,
    store_uploaded_image,
    vision_enabled,
    vision_llm_messages,
)
from src.services.object_storage import object_storage
from src.services.model_access import ensure_model_allowed
from src.services.hermes_access import HermesAccessDenied, require_hermes_capabilities
from src.services.hermes_egress import organization_hermes_model
from src.services.authorization import authorization_service
from src.services.conversation_access import ConversationRole, conversation_access
from src.services.people import names_of
from src.services.session_manager import session_manager
from src.services.llm_client import llm_client
from src.services.model_parameters import resolve_temperature
from src.services.organization_model_settings import organization_model_settings_service
from src.services.runner_runtime import RunnerRuntimeError
from src.services.quota import (
    QuotaExceededError,
    QuotaService,
    get_quota_service,
)
from src.models.conversation import SERVER_EXTRA_KEYS, Conversation
from src.models.hermes_session import HermesSession
from src.models.message import Message
from src.models.workflow_run import WorkflowRun, WorkflowRunStatus
from src.repositories.conversation_file_repository import turn_files
from src.services.hermes_previews import turn_previews
from src.repositories.conversation_repository import conversation_repository
from src.repositories.message_repository import message_repository
from src.repositories.workflow_definition_repository import workflow_definition_repository
from src.repositories.image_repository import ImageRepository, ImageRepositoryError
from src.repositories.web_source_repository import (
    WebSourceRepository,
    WebSourceRepositoryError,
)
from src.workflows.conversation import ConversationWorkflow, ConversationInput
from src.services.workflow_authorization import WorkflowDefinitionNotReadable
from src.services.workflow_graph import WorkflowGraphError
from src.services.workflow_run import WorkflowRunNotFound, workflow_run_service
from src.services.interaction import (
    InteractionConflict,
    InteractionNotFound,
    interaction_service,
)

router = APIRouter()
logger = logging.getLogger(__name__)


def _meta() -> Meta:
    return Meta(
        requestId=f"req_{uuid.uuid4().hex}", timestamp=datetime.now(timezone.utc).isoformat()
    )


async def _hermes_conversations(session: AsyncSession, org_id: str, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Those of the conversations a Hermes Agent session was opened for."""
    if not ids:
        return set()
    rows = await session.scalars(
        select(HermesSession.conversation_id)
        .where(HermesSession.org_id == uuid.UUID(org_id), HermesSession.conversation_id.in_(ids))
        .distinct()
    )
    return set(rows)


def _conv_response(
    conv: Conversation,
    org_default_temperature: float | None,
    *,
    hermes: bool = False,
    folder: uuid.UUID | None = None,
    shared: bool = False,
    messages: int = 0,
    space: tuple[uuid.UUID, str] | None = None,
) -> ConversationResponse:
    return ConversationResponse(
        shared=shared,
        space=ConversationSpace(id=str(space[0]), name=space[1]) if space else None,
        messageCount=messages,
        id=str(conv.id),
        folderId=str(folder) if folder else None,
        title=conv.title,
        model=conv.model,
        status=conv.status or "active",
        lastMessageAt=conv.last_message_at.isoformat() if conv.last_message_at else None,
        createdAt=conv.created_at.isoformat(),
        temperature=resolve_temperature(conv.temperature, org_default_temperature),
        # A bound agent of the administrator's takes precedence over the generic Hermes.
        agent="hermes" if hermes and conv.agent_definition_id is None else None,
        agentDefinitionId=str(conv.agent_definition_id) if conv.agent_definition_id else None,
    )


async def _folders_of(
    session: AsyncSession, user: UserInfo, ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    return await conversation_folder_service.folders_of(session, uuid.UUID(user.org_id or ""), ids)


async def _spaces_of(
    session: AsyncSession, user: UserInfo, ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[uuid.UUID, str]]:
    from src.services.spaces import space_service

    return await space_service.of_conversations(session, authorization_subject(user), ids)


async def _shared_among(session: AsyncSession, user: UserInfo, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    return await conversation_share_service.shared_among(session, uuid.UUID(user.org_id or ""), ids)


async def _message_counts(session: AsyncSession, user: UserInfo, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    return await message_repository.count_by_conversations(session, uuid.UUID(user.org_id or ""), ids)


async def _one_conversation_response(
    session: AsyncSession, user: UserInfo, conv: Conversation, org_default_temperature: float | None
) -> ConversationResponse:
    hermes = await _hermes_conversations(session, user.org_id or "", [conv.id])
    folders = await _folders_of(session, user, [conv.id])
    shared = await _shared_among(session, user, [conv.id])
    counts = await _message_counts(session, user, [conv.id])
    spaces = await _spaces_of(session, user, [conv.id])
    return _conv_response(
        conv,
        org_default_temperature,
        hermes=conv.id in hermes,
        folder=folders.get(conv.id),
        shared=conv.id in shared,
        messages=counts.get(conv.id, 0),
        space=spaces.get(conv.id),
    )


def _msg_response(msg: Message, author: PersonName | None = None) -> MessageResponse:
    extra = msg.extra if isinstance(msg.extra, dict) else {}
    return MessageResponse(
        id=str(msg.id),
        role=msg.role,
        content=msg.content,
        model=msg.model,
        toolCalls=msg.tool_calls if isinstance(msg.tool_calls, list) else [],
        toolResults=msg.tool_results if isinstance(msg.tool_results, dict) else {},
        createdAt=msg.created_at.isoformat(),
        faithfulnessScore=extra.get("faithfulness_score"),
        faithfulnessReason=extra.get("faithfulness_reason"),
        turnId=(
            str(turn_id)
            if (turn_id := getattr(msg, "turn_id", None)) is not None
            else None
        ),
        sourceIds=extra.get("web_source_ids", []),
        unsupportedSourceIds=extra.get("unsupported_web_source_ids", []),
        imageIds=extra.get("image_ids", []),
        files=extra.get("files", []),
        previews=extra.get("previews", []),
        failed=extra.get("failed") is True,
        author=author,
    )


def _parse_conversation_id(conversation_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(conversation_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid conversation id",
        ) from exc


def _quota_platform_exception(exc: QuotaExceededError) -> PlatformException:
    return quota_exceeded_exception(exc)


def _quota_uuid(value: str | None, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(value or "")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid session {field}",
        ) from exc


def _parse_provider_usage(
    chunk_json: str,
    *,
    request_id: uuid.UUID,
    org_id: uuid.UUID,
    model: str,
) -> tuple[int, int, int] | None:
    return parse_provider_usage(
        chunk_json, request_id=request_id, org_id=org_id, model=model, log=logger
    )


async def _readable_conversation(
    session: AsyncSession, conversation_id: str, user: UserInfo
) -> tuple["Conversation", ConversationRole]:
    """The caller's own conversation, or one shared with them. For reading routes only."""
    try:
        return await _get_owned_conversation(session, conversation_id, user), ConversationRole.OWNER
    except HTTPException as refused:
        if refused.status_code != status.HTTP_403_FORBIDDEN:
            raise
        access = await conversation_access.resolve(session, user, _parse_conversation_id(conversation_id))
        if access is None:
            raise
        return access.conversation, access.role


async def _get_owned_conversation(
    session: AsyncSession,
    conversation_id: str,
    user: UserInfo,
    *,
    allow_deleted: bool = False,
    write: bool = False,
) -> "Conversation":
    conversation_uuid = _parse_conversation_id(conversation_id)
    if write:
        from src.models.data_identity import ConversationIdentity
        from src.services.conversation_lifecycle import lock_active_conversation
        owner = await session.scalar(select(ConversationIdentity).where(ConversationIdentity.id == conversation_uuid, ConversationIdentity.org_id == uuid.UUID(user.org_id or "")))
        if owner is not None and str(owner.user_id) == user.user_id:
            await lock_active_conversation(session, owner.org_id, owner.id)
            session.info["conversation_fence"] = (owner.org_id, owner.id, owner.generation)
    conv = await conversation_repository.get(session, str(conversation_uuid))
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )
    if str(conv.user_id) != user.user_id or str(conv.org_id) != user.org_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied",
        )
    # DELETE only sets status="deleted" (soft delete) — every other route
    # through this helper used to keep working on a "deleted" conversation
    # exactly as if nothing happened (GET/PATCH/cancel/stream), only the
    # list endpoint filtered it out.
    if conv.status == "deleted" and not allow_deleted:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Conversation was deleted",
        )
    return conv


async def _get_conversation_to_send_in(
    session: AsyncSession, conversation_id: str, user: UserInfo
) -> tuple["Conversation", bool]:
    """The conversation a turn is sent in, under its write fence, and whether the sender
    is a participant rather than the owner. Everything else a write changes stays the
    owner's, through `_get_owned_conversation`."""
    try:
        return await _get_owned_conversation(session, conversation_id, user, write=True), False
    except HTTPException as refused:
        if refused.status_code != status.HTTP_403_FORBIDDEN:
            raise
        access = await conversation_access.resolve(session, user, _parse_conversation_id(conversation_id))
        if access is None or access.role is not ConversationRole.PARTICIPANT:
            raise
    from src.services.conversation_lifecycle import lock_active_conversation

    # Behind the same fence as the owner's writes, so archiving cannot interleave.
    identity = await lock_active_conversation(session, access.conversation.org_id, access.conversation.id)
    session.info["conversation_fence"] = (identity.org_id, identity.id, identity.generation)
    return access.conversation, True


async def _require_participant_turn(session: AsyncSession, request: ChatRequest, conv: "Conversation") -> None:
    """What a participant may ask of a turn: to be answered by what the owner chose. The
    conversation's settings are not theirs, and nothing they hold in files or uploads is
    kept apart from the owner's yet."""
    message = request.messages[-1]
    if (
        request.workflow_id is not None
        or request.agent is not None
        or message.image_ids
        or message.file_ids
        or (request.agent_definition_id not in (None, conv.agent_definition_id))
        or (conv.agent_definition_id is None and request.model != conv.model)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A participant sends turns with the conversation's own settings",
        )
    if conv.id in await _hermes_conversations(session, str(conv.org_id), [conv.id]):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


async def _signal_or_start_conversation_workflow(
    temporal_client: Client,
    conversation_id: str,
    message: dict[str, Any],
) -> str | None:
    # A plain signal-then-catch-NOT_FOUND-then-start here used to race:
    # two concurrent first messages for a brand-new conversation both get
    # NOT_FOUND from the signal attempt, then both call start_workflow with
    # the same workflow_id — the loser's call raised an uncaught
    # WorkflowAlreadyStartedError (500) *after* its message was already
    # saved to the DB. start_signal +
    # id_conflict_policy=USE_EXISTING makes Temporal's server do this
    # atomically in one RPC: start if nothing's running, or just signal
    # whatever's already there — no client-side race window at all.
    handle = await temporal_client.start_workflow(
        ConversationWorkflow.run,
        ConversationInput(conversation_id=conversation_id, lifecycle_generation=int(message.get("lifecycle_generation", 1))),
        id=f"conversation-{conversation_id}",
        task_queue=f"session-{conversation_id}",
        id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
        id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
        start_signal="user_message",
        start_signal_args=[message],
    )

    return handle.result_run_id


async def _mark_workflow_runner_unavailable(
    session: AsyncSession,
    run: WorkflowRun,
) -> None:
    try:
        await workflow_run_service.transition(
            session,
            run.id,
            WorkflowRunStatus.FAILED,
            "runner_unavailable",
        )
        await session.commit()
    except Exception:
        await session.rollback()
        logger.error(
            "failed to mark workflow run unavailable (run_id=%s)",
            run.id,
            exc_info=True,
        )


async def _mark_interaction_turn_unavailable(
    session: AsyncSession,
    user: UserInfo,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
) -> None:
    try:
        await interaction_service.finish_turn(
            session,
            uuid.UUID(user.org_id or ""),
            uuid.UUID(user.user_id),
            conversation_id,
            turn_id,
            status="failed",
        )
        await session.commit()
    except Exception:
        await session.rollback()
        logger.error(
            "failed to mark interaction turn unavailable (turn_id=%s)",
            turn_id,
            exc_info=True,
        )


@router.post("/chat/{conversation_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_generation(
    conversation_id: str,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> None:
    conv, participant = await _get_conversation_to_send_in(session, conversation_id, user)
    cancellation = await interaction_service.cancel_active_turn(
        session, authorization_subject(user), conv.id
    )
    if cancellation is None and participant:
        return
    if cancellation is not None:
        # Persist cancellation before notifying workers: an in-flight web
        # response must fail its live-turn check even while the worker awaits I/O.
        turn_id, targets = cancellation
        await session.commit()
        await interaction_service.signal_turn_cancel(targets, turn_id, conv.id)
        return
    # Preserve cancellation for legacy histories without a durable turn row.
    temporal_client = get_temporal_client()
    handle = temporal_client.get_workflow_handle(f"conversation-{conv.id}")
    await handle.signal("cancel_generation")


def _extract_workflow_call(text: str) -> uuid.UUID | None:
    """Parse a <workflow_call>{"workflow_id": "..."}</workflow_call> marker.

    Mirrors conversation-runner's extract_tool_calls tag/JSON-parse shape
    (conversation-runner/src/workflows/tools.py) — a same-convention sibling,
    not a shared import, since the two services don't share code.

    Tolerant of a missing closing tag: live verification against a real
    (small/fast) model showed it correctly picking a workflow but wrapping
    the reply in a markdown code fence and never emitting
    `</workflow_call>` — reading to end-of-string and parsing the first
    balanced JSON object recovers that case instead of silently discarding
    a correct classification.
    """
    start_tag = "<workflow_call>"
    end_tag = "</workflow_call>"
    idx = text.find(start_tag)
    if idx == -1:
        return None
    payload_start = idx + len(start_tag)
    end = text.find(end_tag, payload_start)
    payload = text[payload_start:end] if end != -1 else text[payload_start:]
    payload = payload.strip()
    if payload.endswith("```"):
        payload = payload[:-3].rstrip()
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError:
        try:
            parsed, _ = json.JSONDecoder().raw_decode(payload)
        except json.JSONDecodeError:
            return None
    if not isinstance(parsed, dict):
        return None
    raw_id = parsed.get("workflow_id")
    if not isinstance(raw_id, str):
        return None
    try:
        return uuid.UUID(raw_id)
    except ValueError:
        return None


async def _maybe_classify_workflow(
    session: AsyncSession,
    quota: QuotaService,
    user: UserInfo,
    request: ChatRequest,
    subject: AuthorizationSubject,
) -> uuid.UUID | None:
    """Auto-route a turn to a workflow the caller never explicitly picked.

    Only ever runs the classification LLM call when the org has at least one
    accessible, auto_routable workflow — every org without an opt-in
    definition pays zero extra LLM calls per turn. Any failure (no match,
    malformed output, an id outside the accessible set, a network error)
    falls back to None (ordinary chat) rather than raising — a user who
    never touched the workflow picker should never see a workflow-specific
    error surfaced from a routing attempt they didn't ask for.
    """
    candidates = await workflow_definition_repository.list_accessible(
        session, subject, auto_routable_only=True
    )
    if not candidates:
        return None

    try:
        await ensure_model_allowed(
            session,
            user.org_id,
            request.model,
            user_id=user.user_id,
            role=user.role,
        )
        await quota.preflight(_quota_uuid(user.org_id, "organization id"))
    except (HTTPException, QuotaExceededError):
        return None

    candidate_ids = {candidate.id for candidate in candidates}
    listing = "\n".join(
        f"- id={candidate.id} name={candidate.name}: {candidate.description or ''}"
        for candidate in candidates
    )
    system_prompt = (
        "You route chat turns to background multi-agent workflows. Available "
        f"workflows:\n{listing}\n\n"
        "If the user's message clearly matches exactly one workflow, reply "
        "with exactly this and nothing else, on one line, with no markdown "
        "code fence and no other text: "
        '<workflow_call>{"workflow_id": "<id>"}</workflow_call>. If none '
        "clearly match, reply with nothing."
    )
    llm_request = {
        "model": request.model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": request.messages[-1].content},
        ],
        "temperature": 0.0,
        "max_tokens": 200,
        "stream": True,
        "stream_options": {"include_usage": True},
    }

    org_id = _quota_uuid(user.org_id, "organization id")
    user_id = _quota_uuid(user.user_id, "user id")
    conversation_id = (
        _quota_uuid(request.conversation_id, "conversation id") if request.conversation_id else None
    )
    quota_request_id = uuid.uuid4()
    try:
        await quota.reserve(org_id, user_id, conversation_id, request.model, quota_request_id)
    except QuotaExceededError:
        return None

    full_output = ""
    last_usage: tuple[int, int, int] | None = None
    provider_accepted = False

    async def on_accepted() -> None:
        nonlocal provider_accepted
        provider_accepted = True
        await quota.accept(org_id, quota_request_id)

    try:
        async for chunk_json in llm_client.stream_chat(llm_request, org_id=org_id, on_accepted=on_accepted):
            if not chunk_json:
                continue
            usage = _parse_provider_usage(
                chunk_json, request_id=quota_request_id, org_id=org_id, model=request.model
            )
            if usage is not None:
                last_usage = usage
            try:
                data = json.loads(chunk_json)
                delta = data["choices"][0].get("delta", {}).get("content", "")
                full_output += delta
            except Exception:
                pass
    except Exception:
        logger.warning("workflow auto-routing classification failed", exc_info=True)
        return None
    finally:
        # CancelledError does not derive from Exception. Match the completion
        # proxy's bounded, shielded refund so task cancellation cannot strand
        # an unaccepted reservation or be replaced by a cleanup exception.
        if not provider_accepted:
            try:
                await asyncio.wait_for(
                    asyncio.shield(quota.cancel(org_id, quota_request_id)),
                    timeout=3.0,
                )
            except Exception:
                logger.warning(
                    "quota cancellation failed for auto-routing classification",
                    exc_info=True,
                )

    if last_usage is not None:
        try:
            await quota.complete(org_id, quota_request_id, *last_usage)
        except Exception:
            logger.warning("quota completion failed for auto-routing classification", exc_info=True)
    workflow_id = _extract_workflow_call(full_output)
    if workflow_id is None or workflow_id not in candidate_ids:
        return None
    return workflow_id


async def _hermes_model(
    session: AsyncSession, user: UserInfo, model_id: str | None = None
) -> str:
    """The effective Hermes model, once Hermes is on and allowed for the user."""
    if not settings.HERMES_ENABLED:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hermes is not available")
    try:
        await require_hermes_capabilities(session, authorization_subject(user))
    except HermesAccessDenied as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": exc.code}) from None
    model = model_id or await organization_hermes_model(session, uuid.UUID(user.org_id or ""))
    if model is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Hermes is not set up for this organization"
        )
    return model


def _hermes_instructions(agent: ChatAgentTurn) -> str:
    """The agent's instructions, with what it may consult and what it may not ask."""
    parts = [agent.system_prompt]
    if agent.knowledge_bases:
        listing = "\n".join(f"- {base['name']}: knowledgeBaseId {base['id']}" for base in agent.knowledge_bases)
        parts.append(
            "Knowledge bases you may search with knowledge_search, by passing knowledgeBaseId "
            "(without it the search covers the files attached to this conversation):\n" + listing
        )
    if not agent.ask_user_enabled:
        parts.append("You cannot ask the user questions: decide with reasonable assumptions and state them.")
    return "\n\n".join(parts)


class ChatAgent(BaseModel):
    id: Literal["hermes"]


@router.get("/chat/agents", response_model=ApiResponse[list[ChatAgent]])
async def chat_agents(
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[ChatAgent]]:
    """The agents the composer offers: those a chat turn would accept now."""
    agents: list[ChatAgent] = []
    try:
        model = await _hermes_model(session, user)
        await ensure_model_allowed(session, user.org_id, model, user_id=user.user_id, role=user.role)
    except HTTPException:
        pass
    else:
        agents.append(ChatAgent(id="hermes"))
    return ApiResponse(data=agents, meta=_meta())


async def _chat_agent(session: AsyncSession, subject: AuthorizationSubject, agent_id: uuid.UUID) -> ChatAgentTurn:
    """The agent for this turn, or the refusal a user gets for one they may not use."""
    try:
        return await agent_authorization_service.require_chat_agent(session, subject, agent_id)
    except AgentDefinitionNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found") from None
    except AgentDependencyAccessDenied:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Agent dependencies are not accessible"
        ) from None


class ChatAgentDefinition(BaseModel):
    id: str
    name: str
    description: str | None = None
    modelId: str
    # "hermes": runs in a Hermes sandbox (files, previews), using its effective Hermes model.
    kind: Literal["agent", "hermes"] = "agent"


@router.get("/chat/agent-definitions", response_model=ApiResponse[list[ChatAgentDefinition]])
async def chat_agent_definitions(
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[ChatAgentDefinition]]:
    """The administrator's agents the composer offers: those a chat turn would accept now."""
    subject = authorization_subject(user)
    # Resolve each model once, without gating own-model agents on the organization's model.
    hermes_models: dict[str | None, str | None] = {}
    offered: list[ChatAgentDefinition] = []
    for agent in await agent_definition_repository.list_accessible(session, subject):
        if agent.kind == "hermes":
            selected_model = None if agent.use_org_hermes_model else agent.model_id
            if selected_model not in hermes_models:
                try:
                    model = await _hermes_model(session, user, selected_model)
                    await ensure_model_allowed(
                        session, user.org_id, model, user_id=user.user_id, role=user.role
                    )
                except HTTPException:
                    hermes_models[selected_model] = None
                else:
                    hermes_models[selected_model] = model
            resolved_model = hermes_models[selected_model]
            if resolved_model is None:
                continue
            model_id = resolved_model
        else:
            try:
                await agent_authorization_service.require_executable(session, subject, agent.id)
                await ensure_model_allowed(
                    session, user.org_id, agent.model_id, user_id=user.user_id, role=user.role
                )
            except (AgentDefinitionNotFound, AgentDependencyAccessDenied, HTTPException):
                continue
            model_id = agent.model_id
        offered.append(
            ChatAgentDefinition(
                id=str(agent.id),
                name=agent.name,
                description=agent.description,
                modelId=model_id,
                kind="hermes" if agent.kind == "hermes" else "agent",
            )
        )
    return ApiResponse(data=offered, meta=_meta())


async def _require_sendable_uploads(
    session: AsyncSession, request: ChatRequest, conv: "Conversation", model: str
) -> None:
    if not settings.IMAGES_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Images are disabled"
        )
    # A workflow's agents use their own models; the chat proxy inlines the
    # images only for those marked as vision models.
    if request.workflow_id is None and not await vision_enabled(
        session, conv.org_id, model
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="This model does not accept images",
        )
    try:
        await check_unclaimed_uploads(session, conv.org_id, conv.id, request.messages[-1].image_ids)
    except ImageUploadError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Image is not available"
        ) from exc


def _with_files_note(content: str, files: list[dict[str, Any]]) -> str:
    """The turn's text for Hermes, naming where the files the user gave it
    are; the stored message keeps the user's own words."""
    if not files:
        return content
    listed = "\n".join(f"- {item['path']} ({item['contentType']}, {item['sizeBytes']} bytes)" for item in files)
    return f"{content}\n\n[The user attached these files; they are in your workspace:\n{listed}]"


@router.post("/chat/stream")
async def chat_stream(
    request: ChatRequest,
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
    quota: QuotaService = Depends(get_quota_service),
) -> StreamingResponse:
    if not request.conversation_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="conversation_id is required",
        )
    conversation_id = request.conversation_id
    user_message = request.messages[-1]
    turn_id = uuid.uuid4()
    workflow_run: WorkflowRun | None = None

    conv, participant = await _get_conversation_to_send_in(session, conversation_id, user)
    # Read now: a rollback below expires the row.
    conversation_owner = str(conv.user_id)
    if participant:
        await _require_participant_turn(session, request, conv)
        # Their turn runs on what the owner set up: the stored agent, else the stored model.
        request = request.model_copy(
            update={"agent_definition_id": conv.agent_definition_id, "model": conv.model}
        )
    # What this turn may use: limited by everyone who can read the conversation.
    subject = await authorization_service.in_conversation(session, authorization_subject(user), conv.id)
    upload_ids = user_message.image_ids
    turn_model = request.model
    chat_agent: ChatAgentTurn | None = None
    if request.agent_definition_id is not None:
        chat_agent = await _chat_agent(session, subject, request.agent_definition_id)
        turn_model = chat_agent.model_id
    # An administrator's Hermes agent runs the Hermes turn, on top of its own instructions.
    hermes = request.agent == "hermes" or (chat_agent is not None and chat_agent.kind == "hermes")
    if participant and hermes:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    if chat_agent is not None and chat_agent.kind == "hermes":
        # The conversation's workspace belongs to the first Hermes agent that ran in it.
        if conv.hermes_agent_definition_id not in (None, chat_agent.id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This conversation's workspace belongs to another agent",
            )
        if conv.hermes_agent_definition_id is None:
            conv.hermes_agent_definition_id = chat_agent.id
    wanted_agent_id = chat_agent.id if chat_agent else None
    if conv.agent_definition_id != wanted_agent_id:
        conv.agent_definition_id = wanted_agent_id
    if hermes:
        turn_model = await _hermes_model(
            session, user, chat_agent.hermes_model if chat_agent is not None else None
        )
        if upload_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Hermes does not take images yet",
            )
    if upload_ids:
        await _require_sendable_uploads(session, request, conv, turn_model)
    file_ids = user_message.file_ids
    if file_ids:
        if not hermes:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Only Hermes Agent takes files",
            )
        try:
            await check_unclaimed_files(session, conv.org_id, conv.id, file_ids)
        except FileUploadError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="File is not available"
            ) from exc
    claimed_files: list[dict[str, Any]] = []

    effective_workflow_id = request.workflow_id
    auto_routed = False
    if effective_workflow_id is None and not hermes and chat_agent is None and not participant:
        effective_workflow_id = await _maybe_classify_workflow(session, quota, user, request, subject)
        auto_routed = effective_workflow_id is not None

    if effective_workflow_id is not None:
        message = Message(
            id=uuid.uuid4(),
            conversation_id=_parse_conversation_id(conversation_id),
            org_id=_quota_uuid(user.org_id, "organization id"),
            user_id=_quota_uuid(user.user_id, "user id"),
            role="user",
            content=user_message.content,
            model=None,
            turn_id=turn_id,
        )
        session.add(message)
        try:
            await session.flush()
            if upload_ids:
                try:
                    claimed = await claim_uploads(
                        session, conv.org_id, conv.id, turn_id, upload_ids
                    )
                except ImageUploadError as exc:
                    # A lost race for the upload, not a workflow failure: no
                    # fallback to ordinary chat.
                    await session.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT, detail="Image is not available"
                    ) from exc
                message.extra = {"image_ids": claimed}
            workflow_run = await workflow_run_service.create_authorized_run(
                session,
                subject,
                effective_workflow_id,
                _parse_conversation_id(conversation_id),
                turn_id,
                message.id,
            )
            supervisor = workflow_run.execution_snapshot.get("supervisor")
            if not isinstance(supervisor, dict) or not isinstance(supervisor.get("model"), str):
                raise WorkflowGraphError("invalid_snapshot")
            turn_model = supervisor["model"]
            message.model = turn_model
            await quota.preflight(_quota_uuid(user.org_id, "organization id"))
            await interaction_service.begin_turn(
                session,
                authorization_subject(user),
                _parse_conversation_id(conversation_id),
                turn_id,
                workflow_run.id,
            )
            conv.last_message_at = datetime.now(timezone.utc)
            await session.commit()
        except InteractionConflict as exc:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Conversation already has an active turn",
            ) from exc
        except (
            WorkflowDefinitionNotReadable,
            WorkflowRunNotFound,
            WorkflowGraphError,
            QuotaExceededError,
        ) as exc:
            await session.rollback()
            if not auto_routed:
                if isinstance(exc, (WorkflowDefinitionNotReadable, WorkflowRunNotFound)):
                    raise HTTPException(status_code=404, detail="Workflow not found") from exc
                if isinstance(exc, WorkflowGraphError):
                    raise HTTPException(status_code=409, detail="Workflow unavailable") from exc
                raise _quota_platform_exception(exc) from exc
            # Auto-routed pick failed (stale id, TOCTOU race, quota) — the
            # user never asked for this workflow, so fall back to ordinary
            # chat instead of surfacing a workflow-specific error.
            logger.info(
                "workflow auto-routing failed, falling back to ordinary chat",
                exc_info=True,
            )
            effective_workflow_id = None
            workflow_run = None
            turn_model = request.model

    if effective_workflow_id is None:
        await ensure_model_allowed(
            session,
            user.org_id,
            turn_model,
            user_id=user.user_id,
            role=user.role,
        )
        try:
            await quota.preflight(_quota_uuid(user.org_id, "organization id"))
        except QuotaExceededError as exc:
            raise _quota_platform_exception(exc) from exc

        try:
            await interaction_service.begin_turn(
                session,
                authorization_subject(user),
                _parse_conversation_id(conversation_id),
                turn_id,
                None,
            )
        except InteractionConflict as exc:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Conversation already has an active turn",
            ) from exc

        try:
            claimed_images = await claim_uploads(
                session, conv.org_id, conv.id, turn_id, upload_ids
            )
        except ImageUploadError as exc:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Image is not available"
            ) from exc

        try:
            claimed_files = await claim_files(session, conv.org_id, conv.id, turn_id, file_ids)
        except FileUploadError as exc:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="File is not available"
            ) from exc
        extra: dict[str, Any] = {"image_ids": claimed_images} if claimed_images else {}
        if claimed_files:
            extra["files"] = [
                {key: value for key, value in item.items() if key != "path"} for item in claimed_files
            ]
        await message_repository.create(
            session,
            conversation_id=conversation_id,
            org_id=user.org_id,
            user_id=user.user_id,
            role="user",
            content=user_message.content,
            model=turn_model,
            turn_id=turn_id,
            extra=extra,
        )
        conv.last_message_at = datetime.now(timezone.utc)
        await session.commit()

    langfuse = get_langfuse()
    trace = None
    if langfuse:
        trace = langfuse.trace(
            id=conversation_id,
            session_id=user.user_id,
            user_id=user.user_id,
            metadata={
                "org_id": user.org_id,
                "model": turn_model,
                "conversation_id": conversation_id,
                "workflow_run_id": str(workflow_run.id) if workflow_run else None,
            },
        )
        trace.span(
            name="chat_stream",
            input={
                "messages": sanitize_messages([{"role": "user", "content": user_message.content}]),
                "model": turn_model,
            },
        )

    # Subscribe before the workflow can possibly start publishing — Redis
    # pub/sub drops messages sent before a subscriber joins, and the runner
    # starts emitting events (message-start, thinking-delta, ...) within
    # milliseconds of being signaled.
    # user.org_id, not conv.org_id: the auto-routing fallback above may have
    # rolled back the session, which expires conv's attributes — re-reading
    # conv.org_id here would need a fresh SELECT the async session can't do
    # implicitly. user.org_id is already proven equal (checked above).
    channel = f"{user.org_id}:session:{conversation_id}:events"
    pubsub = await event_bus.subscribe_channel(channel)

    from src.services.conversation_lifecycle import begin_operation, settle_operation
    signal_operation = await begin_operation(session, uuid.UUID(user.org_id or ""), uuid.UUID(conversation_id), kind="workflow_signal", operation_key=turn_id)
    signal_operation.workflow_id = f"conversation-{conversation_id}"
    await session.commit()
    try:
        await session_manager.get_or_create(
            conversation_id,
            user.user_id,
            user.org_id,
            generation=signal_operation.generation,
            owner_id=conversation_owner,
        )
    except RunnerRuntimeError as exc:
        if workflow_run is not None:
            await _mark_workflow_runner_unavailable(session, workflow_run)
        else:
            await _mark_interaction_turn_unavailable(session, user, conv.id, turn_id)
        await pubsub.unsubscribe(channel)
        await pubsub.aclose()
        logger.warning("runner_runtime_unavailable", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Runner runtime unavailable",
        ) from exc

    try:
        temporal_client = get_temporal_client()
        web_tools_enabled = settings.WEB_ENABLED and await authorization_service.has_capability(
            session,
            authorization_subject(user),
            Capability.WEB_ACCESS,
        )
        image_generation_enabled = image_editing_enabled = False
        if settings.IMAGES_ENABLED and await authorization_service.has_capability(
            session,
            authorization_subject(user),
            Capability.IMAGES_GENERATE,
        ):
            generation_model, edit_model = await organization_image_models(
                session, uuid.UUID(user.org_id or "")
            )
            image_generation_enabled = bool(generation_model)
            image_editing_enabled = bool(edit_model)
        recent_images: list[dict[str, str]] = []
        if image_editing_enabled:
            recent_images = await recent_conversation_images(
                session, uuid.UUID(user.org_id or ""), conv.id
            )
        signal_payload: dict[str, Any] = {
            "role": "user",
            "content": _with_files_note(user_message.content, claimed_files),
            "turn_id": str(turn_id),
            # An evaluation of the answer runs only on a runner working for the same person.
            "actor_id": user.user_id,
            # Hermes reaches web, images and questions through its own bridge.
            # Hermes asks through its clarify tool, as the turn's questions.
            "user_questions_enabled": settings.USER_QUESTIONS_ENABLED and (chat_agent is None or chat_agent.ask_user_enabled),
            # An agent switches each built-in capability on or off; it never adds
            # one the platform or the user's rights do not allow.
            "web_tools_enabled": web_tools_enabled and not hermes and (chat_agent is None or chat_agent.web_enabled),
            "image_generation_enabled": image_generation_enabled
            and not hermes
            and (chat_agent is None or chat_agent.images_enabled),
            "image_editing_enabled": image_editing_enabled
            and not hermes
            and (chat_agent is None or chat_agent.images_enabled),
        }
        if chat_agent is not None:
            signal_payload["agent"] = {
                "id": str(chat_agent.id),
                "name": chat_agent.name,
                "system_prompt": _hermes_instructions(chat_agent) if hermes else chat_agent.system_prompt,
                "allowed_skill_ids": chat_agent.allowed_skill_ids,
                "knowledge_bases": chat_agent.knowledge_bases,
            }
            # The conversation's own setting, then the agent's, then the
            # organization's (which the runner resolves when none is sent).
            temperature = conv.temperature if conv.temperature is not None else chat_agent.temperature
            if temperature is not None:
                signal_payload["temperature"] = temperature
        if hermes:
            signal_payload["hermes"] = True
        if recent_images:
            signal_payload["recent_images"] = recent_images
        if upload_ids:
            signal_payload["image_ids"] = [str(image_id) for image_id in dict.fromkeys(upload_ids)]
        if workflow_run is None:
            signal_payload["model"] = turn_model
        else:
            signal_payload["workflow_run_id"] = str(workflow_run.id)
        signal_payload["lifecycle_operation_id"] = str(signal_operation.id)
        signal_payload["lifecycle_generation"] = signal_operation.generation
        exact_run_id = await _signal_or_start_conversation_workflow(
            temporal_client,
            conversation_id,
            signal_payload,
        )
        if exact_run_id is None:
            raise RuntimeError("Exact workflow run unavailable")
        from src.services.execution_closure import register_execution
        await register_execution(session, temporal_client, org_id=uuid.UUID(user.org_id or ""), conversation_id=uuid.UUID(conversation_id), generation=signal_operation.generation, workflow_id=f"conversation-{conversation_id}", run_id=uuid.UUID(exact_run_id), wait_for_child_start=True)
        await settle_operation(session, signal_operation, workflow_id=f"conversation-{conversation_id}", run_id=uuid.UUID(exact_run_id))
        await session.commit()
    except Exception as exc:
        logger.warning(
            "conversation_start_unavailable",
            exc_info=True,
            extra={"conversation_id": str(conversation_id)},
        )
        if workflow_run is not None:
            await _mark_workflow_runner_unavailable(session, workflow_run)
        else:
            await _mark_interaction_turn_unavailable(session, user, conv.id, turn_id)
        await pubsub.unsubscribe(channel)
        await pubsub.aclose()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Runner runtime unavailable",
        ) from exc

    async def event_generator() -> AsyncGenerator[str, None]:
        async for event in event_bus.listen(
            pubsub,
            channel,
            timeout_seconds=settings.EVENT_SUBSCRIBE_TIMEOUT,
            reset_timeout_on_message=workflow_run is not None or hermes,
        ):
            event_turn_id = event.get("turn_id")
            if event_turn_id is not None and event_turn_id != str(turn_id):
                continue
            if event["type"] == "keepalive":
                # The listener has already reset the deadline; the browser needs nothing.
                continue
            yield sse_event(event["type"], event["data"])
            if event["type"] == "message-score":
                break
            # The background faithfulness judge (EvaluationWorkflow) publishes
            # its own "message-score" event once it finishes, separately from
            # "done" — if it's running for this turn, keep the connection open
            # a bit longer instead of closing right away, so the UI can pick
            # up the score live instead of only on next reload. Bounded by the
            # same EVENT_SUBSCRIBE_TIMEOUT either way.
            if event["type"] == "done" and not event["data"].get("evaluation_pending"):
                break

    return create_streaming_response(event_generator())


async def _answer_media(
    session: AsyncSession,
    org_id: uuid.UUID,
    conversation_id: uuid.UUID,
    owner_id: uuid.UUID,
    turn_id: uuid.UUID,
    extra: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """The answer shows every image and file its turn made. The runner claims
    the images it saw; Hermes's tool results never reach it, so the turn's
    other images follow them."""
    shown = list((extra or {}).get("image_ids", []))
    turn_images = await ImageRepository(org_id).turn_image_ids(session, conversation_id, owner_id, turn_id)
    shown += [image_id for image_id in turn_images if image_id not in shown]
    if shown:
        extra = {**(extra or {}), "image_ids": shown}
    attached = await turn_files(session, org_id, conversation_id, owner_id, turn_id)
    if attached:
        extra = {**(extra or {}), "files": attached}
    previews = await turn_previews(session, org_id, conversation_id, owner_id, turn_id)
    if previews:
        extra = {**(extra or {}), "previews": previews}
    return extra


async def _conversation_of_runner(session: AsyncSession, conversation_id: str, user: UserInfo) -> "Conversation":
    """The conversation a session token may write to: its user's own, or the one they take
    part in."""
    conv = await conversation_repository.get(session, conversation_id)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    if str(conv.org_id) != user.org_id or (
        str(conv.user_id) != user.user_id and user.participant_in != conv.id
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    return conv


async def _require_turn_of(
    session: AsyncSession, user: UserInfo, conv: "Conversation", turn_id: uuid.UUID | str
) -> None:
    """Only the sender of a turn stores what it produced. The owner may also write for a
    turn that was never recorded."""
    try:
        turn = uuid.UUID(str(turn_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found") from exc
    allowed = await interaction_service.may_write_turn(
        session, conv.org_id, uuid.UUID(user.user_id), conv.id, turn
    )
    if allowed is False or (allowed is None and str(conv.user_id) != user.user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


@router.post("/conversations/{conversation_id}/messages", status_code=status.HTTP_201_CREATED)
async def persist_conversation_message(
    conversation_id: str,
    data: PersistConversationMessageRequest,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> ApiResponse[MessageResponse]:
    if user.raw_claims.get("type") != "session":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only runner session tokens can persist generated messages",
        )
    try:
        session_conversation_id = uuid.UUID(
            str(user.raw_claims.get("conversation_id", ""))
        )
        path_conversation_id = uuid.UUID(conversation_id)
        # Parsed once here so every later use is a 403 on a malformed session
        # identity rather than an unhandled ValueError deeper in the handler.
        session_org_id = uuid.UUID(str(user.org_id or ""))
        session_user_id = uuid.UUID(str(user.user_id or ""))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Session is not bound to this conversation",
        ) from exc
    if session_conversation_id != path_conversation_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Session is not bound to this conversation",
        )

    conv = await _conversation_of_runner(session, conversation_id, user)
    if conv.status == "deleted":
        # The conversation was deleted while a turn was in flight — a 4xx
        # here is caught cleanly by persist_assistant_message's own
        # non-retryable-4xx wrapping (conversation-runner/src/
        # workflows/activities.py, via raise_non_retryable_on_4xx) rather
        # than retried forever.
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Conversation was deleted")

    # Before anything is stored: finishing the turn below would refuse only afterwards.
    await _require_turn_of(session, user, conv, data.turn_id)

    clean_tool_results = dict(data.tool_results or {})
    raw_source_claims = clean_tool_results.pop("__web_sources__", None)
    message_extra: dict[str, Any] | None = None
    if raw_source_claims is not None:
        try:
            source_claims = PersistedWebSourceClaims.model_validate(raw_source_claims)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Invalid web source claims",
            ) from exc
        claimed_ids = tuple(str(source_id) for source_id in source_claims.source_ids)
        try:
            owned_ids = await WebSourceRepository(session_org_id).owned_source_ids(
                session,
                conv.id,
                session_user_id,
                data.turn_id,
                claimed_ids,
            )
        except WebSourceRepositoryError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Sources not found",
            ) from exc
        accepted = list(dict.fromkeys(source_id for source_id in claimed_ids if source_id in owned_ids))
        unsupported = list(
            dict.fromkeys(
                [
                    *(source_id for source_id in claimed_ids if source_id not in owned_ids),
                    *source_claims.unsupported_source_ids,
                ]
            )
        )
        message_extra = {
            "web_source_ids": accepted,
            "unsupported_web_source_ids": unsupported,
        }

    raw_image_claims = clean_tool_results.pop("__images__", None)
    if raw_image_claims is not None:
        try:
            image_claims = PersistedImageClaims.model_validate(raw_image_claims)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Invalid image claims",
            ) from exc
        claimed_images = tuple(dict.fromkeys(str(image_id) for image_id in image_claims.image_ids))
        try:
            owned_images = await ImageRepository(session_org_id).owned_image_ids(
                session, conv.id, session_user_id, data.turn_id, claimed_images
            )
        except ImageRepositoryError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Images not found",
            ) from exc
        message_extra = {
            **(message_extra or {}),
            "image_ids": [image_id for image_id in claimed_images if image_id in owned_images],
        }

    if data.role == "assistant":
        message_extra = await _answer_media(
            session, session_org_id, conv.id, session_user_id, data.turn_id, message_extra
        )

    now = datetime.now(timezone.utc)
    message = await message_repository.upsert_assistant_by_turn(
        session,
        conversation_id=conversation_id,
        turn_id=data.turn_id,
        role=data.role,
        content=data.content,
        model=data.model,
        org_id=user.org_id,
        tool_calls=data.tool_calls,
        tool_results=clean_tool_results or None,
        extra=message_extra,
    )
    if data.role == "assistant":
        try:
            await interaction_service.finish_turn(
                session,
                session_org_id,
                session_user_id,
                conv.id,
                data.turn_id,
                status="completed",
            )
        except InteractionNotFound:
            # Rolling deploy compatibility for turns accepted before the
            # interaction tables/routes became active.
            logger.info("assistant persisted for legacy turn without interaction row")
    conv.last_message_at = now
    await session.commit()
    return ApiResponse(data=_msg_response(message), meta=_meta())


@router.patch("/conversations/{conversation_id}/messages/{turn_id}/score")
async def update_message_score(
    conversation_id: str,
    turn_id: str,
    data: MessageScoreRequest,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> ApiResponse[MessageResponse]:
    """Called by the runner's background EvaluationWorkflow once the
    faithfulness judge finishes (or fails) — see conversation-runner's
    evaluator.py. Persists the score/reason on the assistant message and
    publishes a `message-score` event so an SSE stream still listening for
    this turn (see chat_stream below) can relay it live."""
    if user.raw_claims.get("type") != "session":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only runner session tokens can record evaluation scores",
        )

    conv = await _conversation_of_runner(session, conversation_id, user)
    await _require_turn_of(session, user, conv, turn_id)

    message = await message_repository.update_score_by_turn(
        session,
        conversation_id=conversation_id,
        turn_id=turn_id,
        role="assistant",
        score=data.score,
        reason=data.reason,
    )
    if message is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")

    await event_bus.publish(
        f"{conv.org_id}:session:{conversation_id}:events",
        {
            "type": "message-score",
            "data": {"turn_id": turn_id, "score": data.score, "reason": data.reason},
            "turn_id": turn_id,
        },
    )

    return ApiResponse(data=_msg_response(message), meta=_meta())


@router.post("/chat/completions")
async def chat_completions(
    request: ChatCompletionRequest,
    http_request: Request,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
    quota: QuotaService = Depends(get_quota_service),
) -> StreamingResponse:
    """OpenAI-compatible chat completions endpoint used by runner containers."""
    if not await authorization_service.has_capability(
        session, authorization_subject(user), Capability.CHAT_SEND
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing capability: chat.send",
        )
    await ensure_model_allowed(
        session,
        user.org_id,
        request.model,
        user_id=user.user_id,
        role=user.role,
    )
    raw_session_conversation = (
        user.raw_claims.get("conversation_id")
        if user.raw_claims.get("type") == "session"
        else None
    )
    # Resolved before the commit below: image rows are read under the same
    # org-scoped, conversation-fenced transaction as the checks above.
    vision_images = await select_vision_images(
        session,
        uuid.UUID(user.org_id or ""),
        uuid.UUID(str(raw_session_conversation)) if raw_session_conversation else None,
        request.model,
        [m.image_ids for m in request.messages],
    )
    # Authorization can reopen the generation-fenced transaction. Release it
    # before quota/provider I/O and the response's request-scoped dependency
    # lifetime. Durable execution receipts keep archive blocked while work runs.
    await session.commit()
    llm_request = {
        "model": request.model,
        "messages": await vision_llm_messages(
            [(m.role, m.content, m.image_ids) for m in request.messages],
            vision_images,
            object_storage,
        ),
        "temperature": request.temperature,
        "max_tokens": request.max_tokens,
        # Always stream upstream regardless of request.stream — this
        # endpoint always returns a StreamingResponse (below), so honoring
        # stream=False would need an entirely different, buffered code path
        # that doesn't exist. llm_client.stream_chat only parses SSE
        # ("data: " lines); requesting a non-streamed completion from the
        # gateway silently yields zero matching lines — an empty response
        # with no error. The only real caller
        # (conversation-runner) already always sends stream=True.
        "stream": True,
        "stream_options": {"include_usage": True},
    }

    org_id = _quota_uuid(user.org_id, "organization id")
    user_id = _quota_uuid(user.user_id, "user id")
    raw_conversation_id = user.raw_claims.get("conversation_id")
    conversation_id = (
        _quota_uuid(str(raw_conversation_id), "conversation id")
        if raw_conversation_id is not None
        else None
    )
    quota_request_id = uuid.uuid4()
    try:
        await quota.reserve(
            org_id,
            user_id,
            conversation_id,
            request.model,
            quota_request_id,
            workflow_run_id=request.workflow_run_id,
            workflow_phase=request.workflow_phase,
            workflow_node_key=request.workflow_node_key,
        )
    except QuotaExceededError as exc:
        raise _quota_platform_exception(exc) from exc

    langfuse = get_langfuse()
    generation = None
    if langfuse:
        generation = langfuse.generation(
            trace_id=user.raw_claims.get("conversation_id"),
            name="chat_completions",
            model=request.model,
            input={
                "messages": sanitize_messages(
                    [{"role": m.role, "content": m.content} for m in request.messages]
                )
            },
            model_parameters={
                "temperature": request.temperature,
                "max_tokens": request.max_tokens,
            },
            metadata={
                "workflow_run_id": str(request.workflow_run_id),
                "workflow_phase": request.workflow_phase,
                "workflow_node_key": request.workflow_node_key,
            }
            if request.workflow_run_id is not None
            else None,
        )

    return create_streaming_response(
        proxy_completion_events(
            llm_request,
            quota=quota,
            org_id=org_id,
            request_id=quota_request_id,
            model=request.model,
            generation=generation,
            log=logger,
        )
    )


@router.get("/conversations")
async def list_conversations(
    limit: int = 20,
    cursor: Optional[str] = None,
    folder: uuid.UUID | Literal["none"] | None = None,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[ConversationResponse]]:
    conversations, has_more = await conversation_repository.list_by_user(
        session, user.user_id, user.org_id or "", limit, cursor, folder=folder
    )
    next_cursor = str(conversations[-1].id) if conversations and has_more else None
    org_default_temperature = await organization_model_settings_service.default_temperature(
        session, uuid.UUID(user.org_id or "")
    )
    hermes = await _hermes_conversations(session, user.org_id or "", [c.id for c in conversations])
    folders = await _folders_of(session, user, [c.id for c in conversations])
    shared = await _shared_among(session, user, [c.id for c in conversations])
    counts = await _message_counts(session, user, [c.id for c in conversations])
    spaces = await _spaces_of(session, user, [c.id for c in conversations])
    return ApiResponse(
        data=[
            _conv_response(
                c,
                org_default_temperature,
                hermes=c.id in hermes,
                folder=folders.get(c.id),
                shared=c.id in shared,
                messages=counts.get(c.id, 0),
                space=spaces.get(c.id),
            )
            for c in conversations
        ],
        meta=_meta(),
        pagination=Pagination(cursor=next_cursor, hasMore=has_more),
    )


@router.post("/conversations")
async def create_conversation(
    data: ConversationCreate,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[ConversationResponse]:
    conv = await chat_service.create_conversation(session, user, data)
    org_default_temperature = await organization_model_settings_service.default_temperature(
        session, uuid.UUID(user.org_id or "")
    )
    return ApiResponse(data=_conv_response(conv, org_default_temperature), meta=_meta())


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: uuid.UUID | None = None,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> ApiResponse[dict[str, Any]]:
    conv, role = await _readable_conversation(session, conversation_id, user)
    viewing = role is not ConversationRole.OWNER
    try:
        page = await message_repository.list_by_conversation(
            session, conversation_id, limit=limit + 1,
            cursor=str(cursor) if cursor is not None else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid message history cursor") from exc
    has_more = len(page) > limit
    messages = page[:limit]
    org_default_temperature = await organization_model_settings_service.default_temperature(
        session, uuid.UUID(user.org_id or "")
    )
    hermes = await _hermes_conversations(session, user.org_id or "", [conv.id])
    folders = {} if viewing else await _folders_of(session, user, [conv.id])
    authors = await names_of(
        session,
        conv.org_id,
        [conv.user_id, *(m.user_id for m in messages if m.role == "user")],
    )
    shared = set() if viewing else await _shared_among(session, user, [conv.id])
    counts = await _message_counts(session, user, [conv.id])
    spaces = await _spaces_of(session, user, [conv.id])
    described = _conv_response(
        conv,
        org_default_temperature,
        hermes=conv.id in hermes,
        folder=folders.get(conv.id),
        shared=conv.id in shared,
        messages=counts.get(conv.id, 0),
        space=spaces.get(conv.id),
    ).model_dump()
    shown = [_msg_response(m, authors.get(m.user_id) if m.role == "user" and m.user_id else None) for m in messages]
    if viewing:
        # Which of their agents the owner chose is not the conversation's content.
        described["agentDefinitionId"] = None
    return ApiResponse(
        data={
            **described,
            "access": role.value,
            "owner": authors.get(conv.user_id),
            "messages": {
                "data": shown,
                "pagination": {
                    "hasMore": has_more,
                    "cursor": str(messages[-1].id) if has_more else None,
                },
            },
        },
        meta=_meta(),
    )


@router.patch("/conversations/{conversation_id}")
async def update_conversation(
    conversation_id: str,
    data: ConversationUpdate,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[ConversationResponse]:
    conv = await _get_owned_conversation(session, conversation_id, user, write=True)
    update_data = data.model_dump(exclude_unset=True)
    # ConversationUpdate.metadata has no matching Conversation column —
    # repository.update()'s setattr(obj, "metadata", ...) silently created
    # a plain (non-mapped) instance attribute that was never flushed to the
    # DB, so a client setting metadata got a 200 back and the value just
    # vanished. The column is named `extra`.
    if "metadata" in update_data:
        kept = {key: value for key, value in (conv.extra or {}).items() if key in SERVER_EXTRA_KEYS}
        update_data["extra"] = {**(update_data.pop("metadata") or {}), **kept}
    conv = await conversation_repository.update(session, conv, **update_data)
    org_default_temperature = await organization_model_settings_service.default_temperature(
        session, uuid.UUID(user.org_id or "")
    )
    return ApiResponse(
        data=await _one_conversation_response(session, user, conv, org_default_temperature), meta=_meta()
    )


@router.put("/conversations/{conversation_id}/folder")
async def file_conversation(
    conversation_id: str,
    data: ConversationFolderAssignment,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[ConversationResponse]:
    """Puts the conversation into one of the caller's folders, or takes it out with null.
    The conversation itself is not touched, so its place by activity stays."""
    conv = await _get_owned_conversation(session, conversation_id, user, write=True)
    org_id, owner_id, own_id = uuid.UUID(user.org_id or ""), uuid.UUID(user.user_id), conv.id
    try:
        await conversation_folder_service.assign(session, org_id, owner_id, own_id, data.folderId)
    except FolderError as error:
        refuse_folder(error)
    conv = await _get_owned_conversation(session, conversation_id, user)
    org_default_temperature = await organization_model_settings_service.default_temperature(session, org_id)
    return ApiResponse(
        data=await _one_conversation_response(session, user, conv, org_default_temperature), meta=_meta()
    )


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: str,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> None:
    # allow_deleted=True — DELETE stays idempotent: calling it again on an
    # already-deleted conversation (e.g. a UI retry) just succeeds again
    # instead of surfacing the 410 meant for the other, user-facing routes.
    conv = await _get_owned_conversation(session, conversation_id, user, allow_deleted=True, write=True)
    cancellation = await interaction_service.cancel_active_turn(
        session,
        authorization_subject(user),
        conv.id,
    )
    conv.status = "deleted"
    await session.commit()
    if cancellation is not None:
        turn_id, targets = cancellation
        await interaction_service.signal_turn_cancel(targets, turn_id, conv.id)


@router.post("/conversations/{conversation_id}/attachments", status_code=202)
async def attach_file_to_conversation(
    conversation_id: str,
    file: UploadFile = File(...),
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[DocumentResponse]:
    """Attach a file directly to this conversation — lazily provisions a
    hidden, conversation-only knowledge base (and its execute_hybrid_search
    skill) on the first attachment, and shares both across every subsequent
    one. Browser-only: conversation-runner never calls this."""
    conv = await _get_owned_conversation(session, conversation_id, user, write=True)
    doc = await attach_file(session, conv, file)
    return ApiResponse(data=DocumentResponse.model_validate(doc), meta=_meta())


@router.post("/conversations/{conversation_id}/images", status_code=201)
async def upload_conversation_image(
    conversation_id: str,
    file: UploadFile = File(...),
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[UploadedImageResponse]:
    """Store an image the user attaches to their next message. Only vision
    models receive it; that is checked when the message is sent."""
    if not settings.IMAGES_ENABLED:
        raise HTTPException(status_code=403, detail="Image uploads are disabled")
    conv = await _get_owned_conversation(session, conversation_id, user, write=True)
    data = await file.read(settings.IMAGES_UPLOAD_MAX_BYTES + 1)
    try:
        image = await store_uploaded_image(
            session, object_storage, conv.org_id, conv.id, data
        )
    except ImageContentError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unsupported or oversized image",
        ) from exc
    await session.commit()
    return ApiResponse(
        data=UploadedImageResponse(
            imageId=str(image.id),
            contentType=image.content_type,
            width=image.width,
            height=image.height,
        ),
        meta=_meta(),
    )


@router.delete(
    "/conversations/{conversation_id}/images/{image_id}", status_code=204
)
async def delete_unsent_conversation_image(
    conversation_id: str,
    image_id: uuid.UUID,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> None:
    """Discard an upload the user removed before sending. Images a message
    already carries stay part of the conversation."""
    conv = await _get_owned_conversation(session, conversation_id, user, write=True)
    storage_key = await delete_unclaimed_upload(session, conv.org_id, conv.id, image_id)
    if storage_key is None:
        raise HTTPException(status_code=404, detail="Image not found")
    await session.commit()
    try:
        await object_storage.delete(storage_key)
    except Exception:
        # The row is gone, so nothing references the object any more.
        logger.warning("unsent image object not deleted", exc_info=True)


@router.post("/conversations/{conversation_id}/files", status_code=201)
async def upload_conversation_file(
    conversation_id: str,
    file: UploadFile = File(...),
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[AttachedFile]:
    """Store a file the user attaches to their next message for Hermes
    Agent's workspace; its type comes from its bytes."""
    if not settings.HERMES_ENABLED:
        raise HTTPException(status_code=403, detail="File uploads need Hermes Agent")
    try:
        await require_hermes_capabilities(session, authorization_subject(user))
    except HermesAccessDenied as exc:
        raise HTTPException(status_code=403, detail="File uploads need Hermes Agent") from exc
    conv = await _get_owned_conversation(session, conversation_id, user, write=True)
    data = await file.read(MAX_FILE_BYTES + 1)
    try:
        uploaded = await store_uploaded_file(
            session, object_storage, conv.org_id, conv.id, file.filename or "file", data
        )
    except (FileRejected, FileUploadError) as exc:
        status_code = (
            status.HTTP_409_CONFLICT if exc.code == "file_limit" else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(status_code=status_code, detail={"code": exc.code}) from exc
    await session.commit()
    return ApiResponse(
        data=AttachedFile(
            fileId=str(uploaded.id),
            name=uploaded.name,
            contentType=uploaded.content_type,
            sizeBytes=uploaded.size_bytes,
        ),
        meta=_meta(),
    )


@router.delete("/conversations/{conversation_id}/files/{file_id}", status_code=204)
async def delete_unsent_conversation_file(
    conversation_id: str,
    file_id: uuid.UUID,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> None:
    """Discard an upload the user removed before sending. Files a message
    already carries stay part of the conversation."""
    conv = await _get_owned_conversation(session, conversation_id, user, write=True)
    storage_key = await delete_unclaimed_file(session, conv.org_id, conv.id, file_id)
    if storage_key is None:
        raise HTTPException(status_code=404, detail="File not found")
    await session.commit()
    try:
        await object_storage.delete(storage_key)
    except Exception:
        # The row is gone, so nothing references the object any more.
        logger.warning("unsent file object not deleted", exc_info=True)


class LifecycleExecutionRequest(BaseModel):
    workflow_id: str
    run_id: uuid.UUID


@router.post("/conversations/{conversation_id}/executions")
async def register_conversation_execution(
    conversation_id: uuid.UUID,
    data: LifecycleExecutionRequest,
    user: UserInfo = Depends(get_current_user_or_session),
    session: AsyncSession = Depends(get_service_db_session),
) -> dict[str, Any]:
    from src.services.execution_closure import ClosureBlocked, register_execution
    if user.raw_claims.get("type") != "session" or user.raw_claims.get("conversation_id") != str(conversation_id):
        raise HTTPException(403, "Session is not bound to this conversation")
    # History RPCs must not retain admission locks while sibling activities or
    # cancellation need the same owner. register_execution reacquires the exact
    # original generation only when persisting the verified identities.
    await session.commit()
    try:
        async with asyncio.timeout(20):
            row = await register_execution(session, get_temporal_client(), org_id=uuid.UUID(user.org_id or ""), conversation_id=conversation_id, generation=int(user.raw_claims.get("generation", 1)), workflow_id=data.workflow_id, run_id=data.run_id)
    except TimeoutError as exc:
        raise HTTPException(503, "execution_observation_unavailable") from exc
    except ClosureBlocked as exc:
        raise HTTPException(503 if exc.retryable_registration else 409, str(exc)) from exc
    await session.commit()
    return {"data": {"id":str(row.id)}}
