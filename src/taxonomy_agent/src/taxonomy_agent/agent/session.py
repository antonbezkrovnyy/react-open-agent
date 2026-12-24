"""Agent-local taxonomy session; intentionally exposes no save or publish operation."""

from taxonomy_agent.domain.models.mapping import MappingEdit, TaxonomyObservation
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.research import capability_problem
from taxonomy_agent.services.workbench import TaxonomyWorkbench


class TaxonomySession:
    """Bind one observation, local workbench and per-run feedback identity."""

    def __init__(
        self,
        message: str,
        raw: str,
        observation: TaxonomyObservation,
        base: TaxonomySnapshot,
        *,
        run_id: str,
        case_id: str | None,
        inspection: dict | None = None,
    ) -> None:
        self.message = message
        self.raw = raw
        self.observation = observation
        self.base = base
        self.run_id = run_id
        self.case_id = case_id
        self.inspection = inspection or {}
        self.workbench = TaxonomyWorkbench(base, observation)

    @property
    def parser_id(self) -> str:
        return self.observation.parser.parser_id

    def candidate(self) -> TaxonomySnapshot:
        return self.workbench.candidate()

    def upsert_mapping(self, mapping: MappingEdit | dict) -> dict:
        payload = (
            {key: value for key, value in mapping.model_dump(mode="json").items() if value is not None}
            if isinstance(mapping, MappingEdit)
            else mapping
        )
        return self.workbench.upsert_mapping(payload)

    def preview(self) -> dict:
        return self.workbench.preview()

    def validate(self) -> dict:
        return self.workbench.validate()

    def report(
        self,
        category: str,
        attempt: str,
        tool_name: str = "",
        error: str = "",
        proposed_contract: str = "",
        *,
        blocking: bool = True,
    ) -> dict:
        return capability_problem(
            category=category,
            goal=self.message,
            attempt=attempt,
            run_id=self.run_id,
            case_id=self.case_id,
            tool_name=tool_name,
            error=error,
            evidence=[self.raw],
            proposed_contract=proposed_contract,
            blocking=blocking,
        )
