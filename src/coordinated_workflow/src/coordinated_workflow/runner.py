"""Real sequential three-agent workflow for the supported RuBackup onboarding/reuse slice."""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from pathlib import Path
from uuid import uuid4

from agent_core.trajectory import TrajectoryRecorder
from normalization_agent import agent as normalization_agent
from normalization_agent.services.runtime import NormalizationService
from normalization_agent.services.workbench import normalization_work
from normalization_agent.storage.feedback import list_feedback as list_normalization_feedback
from normalization_agent.storage.releases import load_active as load_active_normalization
from parser_agent.agent.cli import make_coordinated_agent
from parser_agent.agent.observation import run_coordinated_observation
from parser_agent.domain import RegistrySnapshot
from parser_agent.services import runtime as parser_runtime
from rule_orchestration import AgentCandidateRun, RuleController, render_mp_formula, run_agent_candidate
from rule_orchestration.domain.models import EvidenceCorpus, PositiveEvidenceCase
from taxonomy_agent import agent as taxonomy_agent
from taxonomy_agent.services.runtime import TaxonomyService

from .config import Settings
from .errors import WorkflowStageError
from .models import CoordinatedRequest


@dataclass
class CoordinatedWorkflowResult:
    """Successful stage composition plus deterministic validation/replay outcomes."""

    run_id: str
    request: CoordinatedRequest
    candidate: AgentCandidateRun
    formula: str
    stages: dict

    @property
    def ok(self) -> bool:
        native = self.candidate.bundle.target("native")
        mp = self.candidate.bundle.target("mp_siem_28.0")
        replay = self.candidate.native.replay
        return bool(
            replay is not None
            and replay.ok
            and native.states.validation.state == "passed"
            and native.states.replay.state == "passed"
            and mp.states.validation.state == "passed"
        )

    def report(self) -> dict:
        native = self.candidate.bundle.target("native")
        mp = self.candidate.bundle.target("mp_siem_28.0")
        replay = self.candidate.native.replay
        return {
            "ok": self.ok,
            "run_id": self.run_id,
            "scope": "rubackup_onboarding_reuse",
            "cross_registry_transaction": False,
            "rule_id": self.request.rule_id,
            "case_id": self.request.case_id,
            "stages": self.stages,
            "acceptance": {
                "spec_hash": self.candidate.spec.content_hash,
                "evidence_hash": self.candidate.spec.evidence_hash,
                "native_validation": native.states.validation.state,
                "native_replay": native.states.replay.state,
                "native_replay_cases": len(replay.cases) if replay is not None else 0,
                "mp_validation": mp.states.validation.state,
                "mp_replay": mp.states.replay.state,
                "mp_external": mp.states.external.state,
                "formula_sha256": hashlib.sha256(self.formula.encode("utf-8")).hexdigest(),
                "formula_matches_round_trip": True,
            },
        }


def _error(code: str, stage: str, run_id: str, stages: dict, **details) -> WorkflowStageError:
    return WorkflowStageError(code, stage=stage, run_id=run_id, details={"stages": stages, **details})


def _submitted_case(case: dict | None, *, stage: str, run_id: str, stages: dict, case_id: str) -> dict:
    if not case or case.get("status") != "submitted":
        raise _error(
            "workflow_case_not_submitted",
            stage,
            run_id,
            stages,
            case_id=case_id,
            actual_status=None if case is None else case.get("status"),
        )
    return case


def _payload(case: dict, name: str, *, stage: str, run_id: str, stages: dict):
    form = case.get("form") or {}
    value = form.get(name)
    if not value:
        raise _error("workflow_payload_missing", stage, run_id, stages, case_id=case["case_id"], field=name)
    return value


def _observation(
    request: CoordinatedRequest,
    corpus: EvidenceCorpus,
    run_id: str,
) -> tuple[PositiveEvidenceCase, dict]:
    selected = next((case for case in corpus.cases if case.case_id == request.case_id), None)
    if not isinstance(selected, PositiveEvidenceCase):
        raise _error(
            "workflow_evidence_case_not_found",
            "preflight",
            run_id,
            {},
            case_id=request.case_id,
        )
    if selected.raw != request.raw:
        raise _error(
            "workflow_evidence_raw_mismatch",
            "preflight",
            run_id,
            {},
            case_id=request.case_id,
        )
    supplied_timezone = request.context.get("timezone")
    if supplied_timezone is not None and supplied_timezone != selected.context.timezone:
        raise _error(
            "workflow_context_mismatch",
            "preflight",
            run_id,
            {},
            case_id=request.case_id,
            expected_timezone=selected.context.timezone,
            actual_timezone=supplied_timezone,
        )
    context = dict(request.context)
    if selected.context.timezone is not None:
        context.setdefault("timezone", selected.context.timezone)
    context.setdefault("reference_time", datetime.now(timezone.utc).isoformat())
    return selected, context


def run_coordinated(
    request: CoordinatedRequest,
    *,
    settings: Settings | None = None,
    parser_snapshot: RegistrySnapshot | None = None,
    normalization_snapshot=None,
    taxonomy_service: TaxonomyService | None = None,
    parser_agent=None,
    parser_runner=run_coordinated_observation,
    normalization_runner=normalization_agent.suggest,
    taxonomy_runner=taxonomy_agent.suggest,
) -> CoordinatedWorkflowResult:
    """Run all three agents in order and assemble their exact submitted payloads.

    This function never resets storage. A later failure leaves prior submissions intact and
    reports their IDs through WorkflowStageError.
    """
    settings = settings or Settings()
    run_id = uuid4().hex
    stages: dict = {}
    run_dir = Path(settings.output_dir) / run_id
    trace_dir = run_dir / "traces"
    trace_dir.mkdir(parents=True, exist_ok=True)

    try:
        corpus = EvidenceCorpus.model_validate(request.evidence).identified()
    except Exception as error:
        raise _error(
            "workflow_agent_failed",
            "preflight",
            run_id,
            stages,
            reason="invalid_evidence",
            exception_type=type(error).__name__,
        ) from error
    _, context = _observation(request, corpus, run_id)

    parser_snapshot = parser_snapshot or parser_runtime.load_active()
    actual_parser = next((item for item in parser_snapshot.parsers if item.parser_id == request.rule_id), None)
    if actual_parser is None:
        raise _error(
            "workflow_parser_not_active",
            "preflight",
            run_id,
            stages,
            rule_id=request.rule_id,
        )
    normalization_snapshot = normalization_snapshot or load_active_normalization()
    if not any(item.parser_id == request.rule_id for item in normalization_snapshot.normalization_profiles):
        raise _error(
            "workflow_normalization_profile_missing",
            "preflight",
            run_id,
            stages,
            rule_id=request.rule_id,
        )
    normalization_service = NormalizationService(parser_snapshot, normalization_snapshot)
    taxonomy_service = taxonomy_service or TaxonomyService(normalization_service, taxonomy="mp_siem_28.0")

    parser_case_ids: list[str] = []
    try:
        response, research_id = parser_runner(
            parser_agent or make_coordinated_agent(),
            request.raw,
            show_response=True,
            show_tools=False,
            compact_tools=True,
            trace_path=trace_dir / "parser.jsonl",
            trace_context={"workflow_run_id": run_id, "workflow_case_id": request.case_id},
            case_started=lambda case: parser_case_ids.append(case["case_id"]),
            mp_formula=request.mp_formula,
        )
        if len(parser_case_ids) != 1:
            raise RuntimeError("parser_case_id_callback_required")
        parser_case_id = parser_case_ids[0]
        parser_case = _submitted_case(
            parser_runtime.get_case(parser_case_id),
            stage="parser",
            run_id=run_id,
            stages=stages,
            case_id=parser_case_id,
        )
        extraction = _payload(
            parser_case,
            "coordinated_extraction",
            stage="parser",
            run_id=run_id,
            stages=stages,
        )
        active_after = parser_runtime.load_active()
        if active_after.version != parser_snapshot.version:
            raise _error(
                "workflow_parser_release_changed",
                "parser",
                run_id,
                stages,
                case_id=parser_case_id,
                base_release=parser_snapshot.version,
                actual_release=active_after.version,
            )
    except WorkflowStageError:
        raise
    except Exception as error:
        raise _error(
            "workflow_agent_failed",
            "parser",
            run_id,
            stages,
            case_id=parser_case_ids[0] if parser_case_ids else None,
            exception_type=type(error).__name__,
        ) from error
    stages["parser"] = {
        "case_id": parser_case_id,
        "research_id": research_id,
        "decision": response.decision,
        "status": "submitted",
        "active_release": parser_snapshot.version,
    }

    normalization_case_ids: list[str] = []
    try:
        normalization_case = normalization_service.start_case(request.rule_id, request.raw, context)
        normalization_case_id = normalization_case["case_id"]
        normalization_case_ids.append(normalization_case_id)
        normalization_result = normalization_runner(
            "For coordinated onboarding/reuse, inspect the active profile and provide the closed "
            "coordinated transformation operations for this parser. Set coordinated=true and the "
            "coordinated_payload, preserve the existing profile, and do not save or publish.",
            request.raw,
            request.rule_id,
            normalization_work(normalization_snapshot, request.rule_id),
            parser_snapshot=parser_snapshot,
            normalization_snapshot=normalization_snapshot,
            context=context,
            allow_save=False,
            allow_publish=False,
            case_id=normalization_case_id,
            trajectory_path=trace_dir / "normalization.jsonl",
            trace_context={"workflow_run_id": run_id, "workflow_case_id": request.case_id},
            checkpoint_interval=settings.normalization_checkpoint_interval,
            target_mode="coordinated",
            mp_formula=request.mp_formula,
        )
        if not normalization_result.get("ok"):
            raise RuntimeError(f"normalization_failed:{normalization_result.get('error')}")
        normalization_case = _submitted_case(
            normalization_service.get_case(normalization_case_id),
            stage="normalization",
            run_id=run_id,
            stages=stages,
            case_id=normalization_case_id,
        )
        transformations = _payload(
            normalization_case,
            "coordinated_payload",
            stage="normalization",
            run_id=run_id,
            stages=stages,
        )
    except WorkflowStageError:
        raise
    except Exception as error:
        raise _error(
            "workflow_agent_failed",
            "normalization",
            run_id,
            stages,
            case_id=normalization_case_ids[0] if normalization_case_ids else None,
            exception_type=type(error).__name__,
        ) from error
    stages["normalization"] = {"case_id": normalization_case_id, "status": "submitted"}

    taxonomy_case_ids: list[str] = []
    try:
        with TrajectoryRecorder(
            trace_dir / "taxonomy.jsonl",
            {"workflow_run_id": run_id, "workflow_case_id": request.case_id},
        ) as trajectory:
            taxonomy_result = taxonomy_runner(
                taxonomy_service,
                request.rule_id,
                request.raw,
                task=(
                    "For coordinated onboarding/reuse, inspect the normalized observation, complete the "
                    "ordinary mapping research, and provide the closed neutral coordinated_event with "
                    "logical value references. Do not save or publish."
                ),
                create_case=True,
                allow_save=False,
                allow_publish=False,
                trajectory=trajectory,
                recursion_limit=settings.taxonomy_recursion_limit,
                target_mode="coordinated",
                mp_formula=request.mp_formula,
            )
        taxonomy_case_id = (taxonomy_result.get("case") or {}).get("case_id")
        if taxonomy_case_id:
            taxonomy_case_ids.append(taxonomy_case_id)
        if not taxonomy_result.get("ok"):
            raise RuntimeError(f"taxonomy_failed:{taxonomy_result.get('error')}")
        if not isinstance(taxonomy_case_id, str):
            raise _error(
                "workflow_case_not_submitted",
                "taxonomy",
                run_id,
                stages,
                case_id="",
            )
        taxonomy_case = _submitted_case(
            taxonomy_service.get_case(taxonomy_case_id),
            stage="taxonomy",
            run_id=run_id,
            stages=stages,
            case_id=taxonomy_case_id,
        )
        event = _payload(
            taxonomy_case,
            "coordinated_event",
            stage="taxonomy",
            run_id=run_id,
            stages=stages,
        )
    except WorkflowStageError:
        raise
    except Exception as error:
        raise _error(
            "workflow_agent_failed",
            "taxonomy",
            run_id,
            stages,
            case_id=taxonomy_case_ids[0] if taxonomy_case_ids else None,
            exception_type=type(error).__name__,
        ) from error
    stages["taxonomy"] = {"case_id": taxonomy_case_id, "status": "submitted"}

    try:
        candidate = run_agent_candidate(
            {
                "rule_id": request.rule_id,
                "description": actual_parser.description,
                "extraction": extraction,
            },
            {"rule_id": request.rule_id, "transformations": transformations},
            {"rule_id": request.rule_id, "event": event},
            evidence=corpus,
        )
        formula = render_mp_formula(candidate.bundle)
        round_tripped = RuleController.loads(RuleController.dumps(candidate.bundle))
        if render_mp_formula(round_tripped) != formula:
            raise RuntimeError("workflow_formula_round_trip_mismatch")
    except Exception as error:
        raise _error(
            "workflow_agent_failed",
            "assembly",
            run_id,
            stages,
            exception_type=type(error).__name__,
        ) from error

    try:
        feedback = {
            "parser": len(parser_runtime.list_feedback("open", agent="parser")),
            "normalization": len(list_normalization_feedback()),
            "taxonomy": len(taxonomy_service.feedback("open")["items"]),
        }
        stages["feedback"] = {"open": feedback, "complete": True}
    except Exception as error:
        stages["feedback"] = {"open": {}, "complete": False, "exception_type": type(error).__name__}
    return CoordinatedWorkflowResult(run_id, request, candidate, formula, stages)
