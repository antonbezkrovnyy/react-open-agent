"""Closed workflow stage failures with partial cross-registry identities."""

WORKFLOW_ERROR_CODES = frozenset({
    "workflow_evidence_case_not_found",
    "workflow_evidence_raw_mismatch",
    "workflow_context_mismatch",
    "workflow_parser_not_active",
    "workflow_normalization_profile_missing",
    "workflow_parser_release_changed",
    "workflow_agent_failed",
    "workflow_case_not_submitted",
    "workflow_payload_missing",
})


class WorkflowStageError(RuntimeError):
    """A stage failure that retains already submitted side effects and their IDs."""

    def __init__(self, code: str, *, stage: str, run_id: str, details: dict | None = None):
        if code not in WORKFLOW_ERROR_CODES:
            raise ValueError(f"unknown workflow error code: {code}")
        super().__init__(code)
        self.code = code
        self.stage = stage
        self.run_id = run_id
        self.details = details or {}

    def report(self) -> dict:
        return {
            "ok": False,
            "run_id": self.run_id,
            "stage": self.stage,
            "error": self.code,
            "details": self.details,
            "scope": "rubackup_onboarding_reuse",
            "cross_registry_transaction": False,
        }
