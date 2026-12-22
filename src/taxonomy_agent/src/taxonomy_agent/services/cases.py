"""Taxonomy case orchestration, code-derived verdicts and one-winner submission."""

from uuid import uuid4

from normalization_agent.domain.models.registry import NormalizationContext
from taxonomy_agent.domain.models.case import CaseForm, CaseResult, ObservationCase
from taxonomy_agent.domain.models.coordinated import COORDINATED_RUBACKUP_PARSER_ID, CoordinatedEventPayload
from taxonomy_agent.domain.models.mapping import MappingResult, TaxonomyObservation
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.runtime import TaxonomyService
from taxonomy_agent.storage import cases as case_repository
from taxonomy_agent.storage.db import Session, engine, session_scope


DRAFT_VERDICTS = {"extend", "new_mapping"}


class TaxonomyCaseService:
    """Coordinate cases without giving the model a persistence or verdict tool."""

    def __init__(self, service: TaxonomyService, *, target_mode: str = "native") -> None:
        if target_mode not in {"native", "mp", "coordinated"}:
            raise ValueError("invalid_tool_arguments")
        self.service = service
        self.target_mode = target_mode

    def start_case(self, parser_id: str, raw: str, context: dict | None = None, *, case_id: str | None = None) -> dict:
        active = self.service.load_active()
        case = ObservationCase(
            case_id=case_id or uuid4().hex,
            parser_id=parser_id,
            raw=raw,
            context=NormalizationContext.model_validate(context or {}),
            base_release=active.version,
            parser_release=self.service.normalization_service.parser_snapshot.version,
            normalization_release=self.service.normalization_service.snapshot.version,
        )
        with session_scope() as session:
            return case_repository.create_case(session, case)

    @staticmethod
    def get_case(case_id: str) -> dict | None:
        with Session(engine()) as session:
            return case_repository.get_case(session, case_id)

    def _observation(self, case: dict) -> TaxonomyObservation | None:
        inspected = self.service.inspect_normalization(case["parser_id"], case["raw"], case["context"])
        if not inspected.get("ok") or inspected.get("observation") is None:
            return None
        return TaxonomyObservation.model_validate(inspected["observation"])

    def derive_verdict(
        self,
        case: dict,
        *,
        candidate: TaxonomySnapshot,
        observation: TaxonomyObservation | None,
        validation: dict,
        preview: dict | None = None,
    ) -> dict:
        """Derive only from base mapping presence and exact candidate validation facts."""
        mapping_preview = preview or {}
        valid = (
            observation is not None
            and validation.get("ok") is True
            and validation.get("state_hash") == candidate.content_hash
            and (not mapping_preview or mapping_preview.get("ok") is True)
        )
        if not valid:
            verdict = "blocked"
        else:
            base = self.service.load_release(case["base_release"])
            had_mapping = base is not None and any(item.parser_id == case["parser_id"] for item in base.mappings)
            changed = candidate.content_hash != (base.content_hash if base is not None else "")
            if changed:
                verdict = "extend" if had_mapping else "new_mapping"
            else:
                verdict = "reuse"
        return {
            "verdict": verdict,
            "parser_id": case["parser_id"],
            "state_hash": candidate.content_hash,
            "validation_errors": validation.get("issues", []),
            "preview_errors": mapping_preview.get("errors", []),
        }

    @staticmethod
    def _missing_reasons(observation: TaxonomyObservation | None, form: CaseForm, candidate: TaxonomySnapshot, parser_id: str) -> list[str]:
        if observation is None:
            return []
        definition = next((item for item in candidate.mappings if item.parser_id == parser_id), None)
        mapped = set() if definition is None else {
            rule.source for rule in definition.mappings if rule.source_kind == "normalized_field"
        }
        declared = definition.unused_normalized_reasons if definition is not None else {}
        form_reasons = form.unused_normalized_reasons or {}
        return sorted(
            field.name
            for field in observation.normalized
            if field.name not in mapped
            and not declared.get(field.name, "").strip()
            and not form_reasons.get(field.name, "").strip()
        )

    def _progress(
        self,
        case: dict,
        form: CaseForm,
        candidate: TaxonomySnapshot,
        observation: TaxonomyObservation | None,
        verdict: dict,
    ) -> tuple[dict, list[str]]:
        missing_reasons = self._missing_reasons(observation, form, candidate, case["parser_id"])
        filled = {
            "reason": bool((form.reason or "").strip()),
            "limitations": verdict["verdict"] != "blocked" or bool((form.limitations or "").strip()),
            "unused_normalized_reasons": not missing_reasons,
        }
        if self.target_mode == "mp":
            filled["mp_formula"] = bool((form.mp_formula or "").strip())
        if self.target_mode == "coordinated" and case["parser_id"] == COORDINATED_RUBACKUP_PARSER_ID:
            filled["coordinated_event"] = form.coordinated_event is not None
            filled["mp_formula"] = bool((form.mp_formula or "").strip())
        outstanding = [name for name, complete in filled.items() if not complete]
        return {**filled, "missing_normalized_reasons": missing_reasons}, outstanding

    def _draft_summary(self, draft: dict | None) -> dict | None:
        if draft is None:
            return None
        return {
            "draft_id": draft["draft_id"],
            "base_release": draft["base_release"],
            "normalization_release": draft["normalization_release"],
            "status": draft["status"],
            "state_hash": draft["snapshot"].content_hash,
        }

    def case_status(
        self,
        case_id: str,
        *,
        candidate: TaxonomySnapshot | None = None,
        observation: TaxonomyObservation | None = None,
        validation: dict | None = None,
        preview: dict | None = None,
    ) -> dict:
        case = self.get_case(case_id)
        if case is None:
            return {"ok": False, "error": "taxonomy_case_not_found", "case_id": case_id}
        form = CaseForm.model_validate(case["form"])
        if form.coordinated_event is not None and case["parser_id"] != COORDINATED_RUBACKUP_PARSER_ID:
            return {"ok": False, "error": "taxonomy_coordinated_scope_forbidden", "case_id": case_id}
        active = self.service.load_active()
        attached = self.service.get_draft(form.draft_id) if form.draft_id else None
        working = attached if attached is not None and attached["status"] == "draft" else None
        published = attached if attached is not None and attached["status"] == "published" else None
        current = candidate or (working["snapshot"] if working is not None else active)
        observed = observation if observation is not None else self._observation(case)
        if validation is None:
            from taxonomy_agent.services.workbench import TaxonomyWorkbench
            if observed is None:
                validation = {"ok": False, "state_hash": current.content_hash, "issues": ["taxonomy_observation_failed"]}
            else:
                validation = TaxonomyWorkbench(current, observed).validate()
        verdict = self.derive_verdict(case, candidate=current, observation=observed, validation=validation, preview=preview)
        filled, outstanding = self._progress(case, form, current, observed, verdict)
        if case["status"] == "submitted" and form.submitted_result is not None:
            verdict = {"verdict": form.submitted_result.verdict, "state_hash": form.submitted_result.state_hash}
            outstanding = []
        next_action = "submit(case_id=...)" if not outstanding else f"set_case(case_id=..., {outstanding[0]}=...)"
        return {
            "ok": True,
            "case_id": case_id,
            "status": case["status"],
            "verdict_preview": verdict,
            "filled": filled,
            "outstanding": outstanding,
            "next_action": next_action,
            "workspace": {
                "case_id": case_id,
                "parser_id": case["parser_id"],
                "base_release": case["base_release"],
                "parser_release": case["parser_release"],
                "normalization_release": case["normalization_release"],
                "state_hash": current.content_hash,
                "verdict": verdict["verdict"],
                "outstanding": list(outstanding),
                "working_draft": self._draft_summary(working),
                "published_draft": self._draft_summary(published),
            },
        }

    def fill_form(
        self,
        case_id: str,
        *,
        parser_id: str,
        draft_id: str | None = None,
        reason: str | None = None,
        limitations: str | None = None,
        unused_normalized_reasons: dict[str, str] | None = None,
        coordinated_event: CoordinatedEventPayload | None = None,
        mp_formula: str | None = None,
        expected_draft_id: str | None = None,
        check_draft_unchanged: bool = False,
    ) -> dict:
        with session_scope() as session:
            case = case_repository.get_case(session, case_id, for_update=True)
            if case is None:
                return {"ok": False, "error": "taxonomy_case_not_found", "case_id": case_id}
            if case["parser_id"] != parser_id:
                return {"ok": False, "error": "taxonomy_case_scope_forbidden", "case_id": case_id}
            if case["status"] == "submitted":
                return {"ok": False, "error": "taxonomy_case_already_submitted", "case_id": case_id}
            if case["status"] == "stale":
                return {"ok": False, "error": "taxonomy_case_stale", "case_id": case_id}
            if (
                self.service.load_active().version != case["base_release"]
                or self.service.normalization_service.parser_snapshot.version != case["parser_release"]
                or self.service.normalization_service.snapshot.version != case["normalization_release"]
            ):
                return {"ok": False, "error": "taxonomy_case_stale", "case_id": case_id}
            form = CaseForm.model_validate(case["form"])
            if isinstance(coordinated_event, dict):
                coordinated_event = CoordinatedEventPayload.model_validate(coordinated_event)
            if coordinated_event is not None and case["parser_id"] != COORDINATED_RUBACKUP_PARSER_ID:
                return {"ok": False, "error": "taxonomy_coordinated_scope_forbidden", "case_id": case_id}
            if check_draft_unchanged and form.draft_id != expected_draft_id:
                return {
                    "ok": False,
                    "error": "taxonomy_case_draft_changed",
                    "expected_draft_id": expected_draft_id,
                    "actual_draft_id": form.draft_id,
                }
            if draft_id is not None and self.service.get_draft(draft_id) is None:
                return {"ok": False, "error": "taxonomy_draft_not_found", "draft_id": draft_id}
            updates = {
                key: value for key, value in {
                    "draft_id": draft_id,
                    "reason": reason,
                    "limitations": limitations,
                    "unused_normalized_reasons": unused_normalized_reasons,
                    "coordinated_event": coordinated_event,
                    "mp_formula": mp_formula,
                }.items() if value is not None
            }
            form = form.model_copy(update=updates)
            updated = case_repository.update_form(session, case_id, form.model_dump(mode="json"))
        return {"ok": updated is not None, "case": updated}

    def submit(
        self,
        case_id: str,
        *,
        candidate: TaxonomySnapshot,
        observation: TaxonomyObservation,
        validation: dict,
        preview: dict,
        blocking_feedback_ids: list[int] | None = None,
        expected_draft_id: str | None = None,
    ) -> dict:
        """Submit exactly once under a case row lock; saving remains a later controller action."""
        if not validation.get("ok") or validation.get("state_hash") != candidate.content_hash:
            return {"ok": False, "error": "taxonomy_case_validation_required", "case_id": case_id}
        with session_scope() as session:
            case = case_repository.get_case(session, case_id, for_update=True)
            if case is None:
                return {"ok": False, "error": "taxonomy_case_not_found", "case_id": case_id}
            if case["parser_id"] != observation.parser.parser_id:
                return {"ok": False, "error": "taxonomy_case_scope_forbidden", "case_id": case_id}
            if case["status"] == "submitted":
                return {"ok": False, "error": "taxonomy_case_already_submitted", "case_id": case_id}
            if case["status"] == "stale":
                return {"ok": False, "error": "taxonomy_case_stale", "case_id": case_id}
            if (
                self.service.load_active().version != case["base_release"]
                or self.service.normalization_service.parser_snapshot.version != case["parser_release"]
                or self.service.normalization_service.snapshot.version != case["normalization_release"]
            ):
                return {"ok": False, "error": "taxonomy_case_stale", "case_id": case_id}
            form = CaseForm.model_validate(case["form"])
            if form.coordinated_event is not None and case["parser_id"] != COORDINATED_RUBACKUP_PARSER_ID:
                return {"ok": False, "error": "taxonomy_coordinated_scope_forbidden", "case_id": case_id}
            if form.draft_id != expected_draft_id:
                return {
                    "ok": False,
                    "error": "taxonomy_case_draft_changed",
                    "expected_draft_id": expected_draft_id,
                    "actual_draft_id": form.draft_id,
                }
            verdict = self.derive_verdict(case, candidate=candidate, observation=observation, validation=validation, preview=preview)
            _, outstanding = self._progress(case, form, candidate, observation, verdict)
            if outstanding:
                return {"ok": False, "error": "taxonomy_case_form_incomplete", "outstanding": outstanding}
            mapping = MappingResult.model_validate({
                key: preview[key] for key in ("ok", "event", "lineage", "errors", "unmapped_normalized")
            })
            definition = next((item for item in candidate.mappings if item.parser_id == case["parser_id"]), None)
            unused_reasons = {
                **({} if definition is None else definition.unused_normalized_reasons),
                **(form.unused_normalized_reasons or {}),
            }
            result = CaseResult(
                verdict=verdict["verdict"],
                parser_id=case["parser_id"],
                parser_release=case["parser_release"],
                normalization_release=case["normalization_release"],
                base_release=case["base_release"],
                draft_id=form.draft_id,
                state_hash=candidate.content_hash,
                reason=(form.reason or "").strip(),
                limitations=[form.limitations.strip()] if form.limitations and form.limitations.strip() else [],
                unused_normalized_reasons=unused_reasons,
                mapping=mapping,
                blocking_feedback_ids=blocking_feedback_ids or [],
            )
            submitted = form.model_copy(update={"submitted_result": result})
            ObservationCase.model_validate({
                key: case[key]
                for key in (
                    "case_id", "parser_id", "raw", "context", "base_release",
                    "parser_release", "normalization_release", "research_id",
                )
            } | {"status": "submitted", "form": submitted.model_dump(mode="json")})
            updated = case_repository.update_form(
                session,
                case_id,
                submitted.model_dump(mode="json"),
                status="submitted",
            )
        return {"ok": updated is not None, "case": updated, "result": result.model_dump(mode="json")}

    def attach_saved_draft(self, case_id: str, draft_id: str, *, expected_state_hash: str) -> dict:
        """Attach only the controller-created draft for the already submitted state."""
        draft = self.service.get_draft(draft_id)
        if draft is None:
            return {"ok": False, "error": "taxonomy_draft_not_found", "draft_id": draft_id}
        if draft["snapshot"].content_hash != expected_state_hash:
            return {"ok": False, "error": "taxonomy_case_draft_changed", "draft_id": draft_id}
        with session_scope() as session:
            case = case_repository.get_case(session, case_id, for_update=True)
            if case is None:
                return {"ok": False, "error": "taxonomy_case_not_found"}
            form = CaseForm.model_validate(case["form"])
            result = form.submitted_result
            if case["status"] != "submitted" or result is None:
                return {"ok": False, "error": "taxonomy_case_form_incomplete"}
            if result.state_hash != expected_state_hash:
                return {"ok": False, "error": "taxonomy_case_draft_changed"}
            result = result.model_copy(update={"draft_id": draft_id})
            form = form.model_copy(update={"draft_id": draft_id, "submitted_result": result})
            updated = case_repository.update_form(session, case_id, form.model_dump(mode="json"))
        return {"ok": updated is not None, "case": updated}

    @staticmethod
    def attach_research(case_id: str, research_id: int) -> dict:
        with session_scope() as session:
            updated = case_repository.update_form(session, case_id, None, research_id=research_id)
        return {"ok": updated is not None, "case": updated}
