"""The one-agent session: three stage sessions alive across a single LLM loop.

Stage order is fixed: parser formula -> normalization profile -> taxonomy mapping.
Each later stage is built on the published result of the earlier one; the MP
parser snapshot (exact formula metadata + observations) is built through the
owning Parser HTTP API and pinned for both downstream stages.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from mp_siem_sdk import MpEvidenceCase, config_from_env, get_mp_siem_sdk, mp_profile_from_env

from mp_authoring.config import settings
from mp_authoring.services.runtime import MpAuthoringRuntime

PARSER_URL = settings.parser_url


class StageError(RuntimeError):
    """A stage refused to start; carries the deterministic error code."""

    def __init__(self, code: str, details: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = details or {}


class MpAuthoringSession:
    """Owns one raw's chain: parser case -> normalization session -> taxonomy session."""

    def __init__(self, runtime: MpAuthoringRuntime, raw: str) -> None:
        self.runtime = runtime
        self.raw = raw
        self.run_id = uuid.uuid4().hex
        self.started_at = datetime.now(UTC).isoformat()
        self.dispatch = runtime.parser_dispatch.execute_observation(raw)
        self.parser_case_id: str | None = None
        self.formula: str | None = None
        self.formula_sha256: str | None = None
        self.last_validated_formula: str | None = None
        self.last_validated_sha: str | None = None
        self.evidence: list[MpEvidenceCase] = []
        self.negative_raws: set[str] = set()
        self.parser_id: str | None = None
        self.family: str | None = None
        self.normalization_runtime: Any = None
        self.normalization_session: Any = None
        self.normalization_published: dict | None = None
        self.taxonomy_service: Any = None
        self.taxonomy_session: Any = None
        self.observation: Any = None
        self.published: dict | None = None

    # ------------------------------------------------------------------ parser
    def validate_formula(self, formula: str, evidence: list[dict]) -> dict:
        """Official SDK compile + replay; enforces the parser observation scope."""
        cases = [
            MpEvidenceCase(case_id=item["case_id"], raw=item["raw"], expect=item.get("expect", "normalized"))
            for item in evidence
        ]
        known = {case.raw for case in cases}
        merged = [*cases, *(item for item in self.evidence if item.raw not in known)]
        report = get_mp_siem_sdk().validate(formula, merged, config_from_env())
        payload = report.model_dump(mode="json")
        if report.ok and report.graph_ok and report.replay_ok:
            from parser_agent.domain.models import PARSER_OBSERVATION_FIELDS

            violations = {
                case.case_id: sorted((case.actual_event or {}).keys())
                for case in report.cases
                if case.status == "normalized" and set((case.actual_event or {}).keys()) != PARSER_OBSERVATION_FIELDS
            }
            if violations:
                return {
                    "ok": False,
                    "error": "mp_parser_scope_violation",
                    "message": "Parser replay must produce only msgid and time; all other assignments are forbidden.",
                    "violations": violations,
                    "validation": payload,
                }
        if report.ok and report.graph_ok and report.replay_ok:
            self.last_validated_formula = formula
            self.last_validated_sha = hashlib.sha256(formula.encode("utf-8")).hexdigest()
            self.evidence = merged
            self.negative_raws |= {case.raw for case in merged if case.expect == "rejected"}
        return payload

    def submit_parser_formula(self, parser_id: str, family: str, log_description: str, reason: str, formula: str) -> dict:
        if self.last_validated_sha is None or hashlib.sha256(formula.encode("utf-8")).hexdigest() != self.last_validated_sha:
            return {"ok": False, "error": "mp_formula_validation_required"}
        if self.parser_case_id is not None:
            return {"ok": False, "error": "mp_parser_case_already_submitted", "case_id": self.parser_case_id}
        case = self.runtime.parser_registry.start_case(self.raw)
        self.parser_case_id = case["case_id"]
        filled = self.runtime.parser_cases.fill_form(
            case["case_id"],
            mp_parser_id=parser_id,
            mp_family=family,
            log_description=log_description,
            reason=reason,
            mp_formula=formula,
            mp_validated_formula_sha256=self.last_validated_sha,
            mp_negative_evidence=sorted(self.negative_raws),
            mp_profile=mp_profile_from_env(),
        )
        if not filled.get("ok"):
            return filled
        from parser_agent.domain.mp.response import MpParserResponse

        response = MpParserResponse(
            decision=self.runtime.parser_cases.decision(case["case_id"], formula, mp_profile_from_env()),
            parser_id=parser_id,
            family=family,
            log_description=log_description,
            reason=reason,
            formula_sha256=self.last_validated_sha,
        )
        marked = self.runtime.parser_registry.mark_case_submitted(case["case_id"], response)
        if not marked.get("ok"):
            return marked
        self.parser_id = parser_id
        self.family = family
        self.formula = formula
        self.formula_sha256 = self.last_validated_sha
        return {"ok": True, "case_id": case["case_id"], "formula_sha256": self.last_validated_sha, "decision": response.decision}

    # ----------------------------------------------------------- normalization
    def start_normalization_stage(self) -> dict:
        if self.formula_sha256 is None:
            raise StageError("mp_formula_validation_required")
        from normalization_agent.agent.session import NormalizationSession
        from normalization_agent.services.mp.runtime import RuntimeMpNormalization
        from normalization_agent.services.mp.snapshot import build_mp_parser_snapshot
        from normalization_agent.services.workbench import normalization_work

        snapshot, error = build_mp_parser_snapshot(
            parser_url=PARSER_URL,
            parser_id=self.parser_id or "",
            raw=self.raw,
            formula_sha256=self.formula_sha256 or "",
            normalization_snapshot=self.runtime.normalization_snapshot,
            client=httpx.Client(timeout=60),
        )
        if snapshot is None:
            details = error if isinstance(error, dict) else {}
            raise StageError(details.get("error", "normalization_maintenance_failed"), details)
        self.normalization_runtime = RuntimeMpNormalization(snapshot)
        work = normalization_work(self.normalization_runtime.snapshot, self.parser_id or "")
        self.normalization_session = NormalizationSession(
            message=f"MP normalization profile for {self.parser_id}",
            raw=self.raw,
            parser_id=self.parser_id or "",
            work=work,
            parser_snapshot=snapshot,
            normalization_snapshot=self.normalization_runtime.snapshot,
            allow_save=True,
            formula_executor=RuntimeMpNormalization.formula_executor,
        )
        return {"ok": True, "parser_release": snapshot.version}

    # --------------------------------------------------------------- taxonomy
    def start_taxonomy_stage(self) -> dict:
        if self.normalization_published is None:
            raise StageError("normalization_release_not_published")
        from taxonomy_agent.engine.observation import build_observation
        from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

        self.normalization_runtime.refresh()
        self.taxonomy_service = RuntimeMpTaxonomy(
            taxonomy=settings.taxonomy_reference,
            normalization_service=self.normalization_runtime,
        )
        from normalization_agent.domain.models.registry import NormalizationResult

        normalized = NormalizationResult.model_validate(self.normalization_runtime.normalize(self.parser_id or "", self.raw, None))
        parser = next(
            (item for item in self.normalization_runtime.parser_snapshot.parsers if item.parser_id == self.parser_id),
            None,
        )
        if parser is None:
            raise StageError("taxonomy_observation_failed", {"parser_id": self.parser_id})
        built = build_observation(
            normalized,
            parser_description=parser.description,
            family=parser.family,
            parser_release=self.normalization_runtime.parser_snapshot.version,
            normalization_release=self.normalization_runtime.snapshot.version,
            field_metadata=self.normalization_runtime.snapshot.normalization_fields,
        )
        observation = built.observation
        if observation is None:
            raise StageError("taxonomy_observation_failed", {"errors": built.errors})
        self.observation = observation
        from taxonomy_agent.agent.session import TaxonomySession

        self.taxonomy_session = TaxonomySession(
            message=f"MP mapping for {self.parser_id}",
            raw=self.raw,
            observation=observation,
            base=self.taxonomy_service.load_active(),
            run_id=self.run_id,
            case_id=None,
        )
        return {"ok": True, "normalization_release": self.normalization_runtime.snapshot.version}

    # ---------------------------------------------------------------- publish
    def publish_chain(self) -> dict:
        """Final gate: MP artifact -> taxonomy save_draft -> publish_draft."""
        if self.taxonomy_session is None or self.formula is None:
            raise StageError("taxonomy_case_form_incomplete")
        preview = self.taxonomy_session.preview()
        if not preview.get("ok"):
            return {"ok": False, "error": "taxonomy_preview_failed", "details": preview.get("errors")}
        from taxonomy_agent.services.mp.artifacts import prepare_mp_artifact

        artifact_report = prepare_mp_artifact(
            self.observation,
            negative_evidence=sorted(self.negative_raws),
            case_id=self.parser_case_id or "",
            research_id=0,
            runtime_run_id=self.run_id,
            taxonomy=settings.taxonomy_reference,
            formula=self.formula or "",
            expected_event=preview["event"],
            parser_observation=None,
        )
        if not artifact_report.get("ok"):
            return {"ok": False, "error": artifact_report.get("error", "taxonomy_mp_validation_failed"), "report": artifact_report}
        mp_artifact = artifact_report["artifact"]
        candidate = self.taxonomy_session.candidate()
        active = self.taxonomy_service.load_active()
        draft = self.taxonomy_service.save_draft(
            candidate,
            normalization_release=self.normalization_runtime.snapshot.version,
            base_release=active.version,
        )
        if not draft.get("ok"):
            return {"ok": False, "error": draft.get("error", "taxonomy_mapping_not_created")}
        publish = self.taxonomy_service.publish_draft(draft["draft_id"], mp_artifact=mp_artifact)
        if not publish.get("ok"):
            return {"ok": False, "error": publish.get("error", "taxonomy_release_not_published")}
        self.published = {
            "ok": True,
            "parser_id": self.parser_id,
            "taxonomy_release": publish.get("version"),
            "normalization_release": self.normalization_runtime.snapshot.version,
            "event": preview["event"],
            "event_id": (preview["event"] or {}).get("id"),
        }
        return self.published
