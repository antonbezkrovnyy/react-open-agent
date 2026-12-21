"""Optional coordinated authoring workflow; existing agents never import this package."""

from .errors import WORKFLOW_ERROR_CODES, WorkflowStageError
from .models import CoordinatedRequest
from .runner import CoordinatedWorkflowResult, run_coordinated

__all__ = [
    "WORKFLOW_ERROR_CODES",
    "CoordinatedRequest",
    "CoordinatedWorkflowResult",
    "WorkflowStageError",
    "run_coordinated",
]
