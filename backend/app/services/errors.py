"""Service-layer errors (mapped to HTTP statuses by the API layer)."""
from __future__ import annotations


class ServiceError(Exception):
    code = "SERVICE_ERROR"


class PreconditionError(ServiceError):
    """The requested operation isn't valid for the story's current state."""

    code = "PRECONDITION_FAILED"


class WorkflowConflictError(ServiceError):
    """Another workflow is already active for the same target."""

    code = "WORKFLOW_CONFLICT"
