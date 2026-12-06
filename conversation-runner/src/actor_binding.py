"""Keeps a turn's activities on the runner of the turn's sender.

A conversation has one task queue, so an activity of a turn that was cancelled or that
finished while the runner was replaced is retried by the replacement, whose token acts for
the next sender. The workflow stamps the sender of the turn it is running on every
activity and child workflow it starts; the worker refuses a stamped activity on a runner
working for someone else. Work without a stamp, such as that of older signals, is not
checked.
"""

from typing import Any

from temporalio import activity
from temporalio.api.common.v1 import Payload
from temporalio.converter import PayloadConverter
from temporalio.exceptions import ApplicationError
from temporalio.worker import (
    ActivityInboundInterceptor,
    ExecuteActivityInput,
    ExecuteWorkflowInput,
    Interceptor,
    StartActivityInput,
    StartChildWorkflowInput,
    StartLocalActivityInput,
    WorkflowInboundInterceptor,
    WorkflowInterceptorClassInput,
    WorkflowOutboundInterceptor,
)

from src.actor_context import HEADER, current_actor


def _stamp(headers: Any) -> dict[str, Payload]:
    actor = current_actor.get()
    stamped = dict(headers)
    if actor is not None:
        stamped[HEADER] = PayloadConverter.default.to_payload(actor)
    return stamped


class _Outbound(WorkflowOutboundInterceptor):
    def start_activity(self, input: StartActivityInput) -> Any:
        input.headers = _stamp(input.headers)
        return super().start_activity(input)

    def start_local_activity(self, input: StartLocalActivityInput) -> Any:
        input.headers = _stamp(input.headers)
        return super().start_local_activity(input)

    async def start_child_workflow(self, input: StartChildWorkflowInput) -> Any:
        input.headers = _stamp(input.headers)
        return await super().start_child_workflow(input)


class _Inbound(WorkflowInboundInterceptor):
    def init(self, outbound: WorkflowOutboundInterceptor) -> None:
        super().init(_Outbound(outbound))

    async def execute_workflow(self, input: ExecuteWorkflowInput) -> Any:
        # A child workflow carries its parent's turn.
        payload = input.headers.get(HEADER)
        if payload is not None:
            current_actor.set(PayloadConverter.default.from_payload(payload, str))
        return await super().execute_workflow(input)


class _ActivityInbound(ActivityInboundInterceptor):
    async def execute_activity(self, input: ExecuteActivityInput) -> Any:
        from src.config import settings

        payload = input.headers.get(HEADER)
        if payload is not None and settings.user_id != PayloadConverter.default.from_payload(payload, str):
            raise ApplicationError(
                f"{activity.info().activity_type} belongs to a turn of another user",
                type="runner_replaced",
                non_retryable=True,
            )
        return await super().execute_activity(input)


class ActorBinding(Interceptor):
    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        return _ActivityInbound(next)

    def workflow_interceptor_class(
        self, input: WorkflowInterceptorClassInput
    ) -> type[WorkflowInboundInterceptor]:
        return _Inbound
