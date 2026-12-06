"""The sender of the turn a workflow is running. Imports nothing, and workflows import it as a
passthrough module, so that the workflow and the interceptors see one copy of it."""

from contextvars import ContextVar

HEADER = "aurum-actor"
# None between turns and for work that predates the binding.
current_actor: ContextVar[str | None] = ContextVar("current_actor", default=None)
