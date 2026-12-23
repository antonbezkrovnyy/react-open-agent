"""Factory case orchestration with code-derived verdicts and one-winner submit."""

from uuid import uuid4

from taxonomy_agent.domain.models.factory import FactoryInput, FactorySnapshot
from taxonomy_agent.domain.models.factory_research import FactoryCaseForm, FactoryCaseResult
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.storage import factory_cases as case_repository
from taxonomy_agent.storage.db import Session, engine, session_scope


class FactoryCaseService:
    """Coordinate Factory cases without exposing persistence or verdict selection to the model."""

    def __init__(self, service: RuntimeNativeTaxonomy) -> None:
        self.service = service

    def start_case(self, record: FactoryInput, base: FactorySnapshot | None, *, case_id: str | None = None) -> dict:
        with session_scope() as session:
            return case_repository.create_case(
                session,
                case_id=case_id or uuid4().hex,
                parser_id=record.observation.parser.parser_id,
                raw=record.observation.raw_evidence,
                base_release=base.version if base is not None else 0,
                parser_release=record.observation.parser.parser_release,
                normalization_release=record.observation.parser.normalization_release,
            )

    @staticmethod
    def get_case(case_id: str) -> dict | None:
        with Session(engine()) as session:
            return case_repository.get_case(session, case_id)

    @staticmethod
    def attach_research(case_id: str, research_id: int) -> dict:
        with session_scope() as session:
            updated = case_repository.update_form(session, case_id, None, research_id=research_id)
        return {"ok": updated is not None, "case": updated}

    def derive_verdict(
        self,
        case: dict,
        *,
        candidate: FactorySnapshot,
        validation: dict,
        preview: dict,
    ) -> dict:
        valid = (
            validation.get("ok") is True
            and preview.get("ok") is True
            and validation.get("state_hash") == candidate.content_hash
        )
        if not valid:
            verdict = "blocked"
        else:
            base = self.service.load_release(case["base_release"])
            had_mapping = base is not None and any(item.parser_id == case["parser_id"] for item in base.mappings)
            changed = candidate.content_hash != (base.content_hash if base is not None else "")
            verdict = ("extend" if had_mapping else "new_mapping") if changed else "reuse"
        return {
            "verdict": verdict,
            "state_hash": candidate.content_hash,
            "validation_errors": validation.get("issues", []),
            "preview_errors": preview.get("errors", []),
        }

    def case_status(self, case_id: str, *, candidate: FactorySnapshot | None = None) -> dict:
        case = self.get_case(case_id)
        if case is None:
            return {"ok": False, "error": "taxonomy_case_not_found", "case_id": case_id}
        form = FactoryCaseForm.model_validate(case["form"])
        outstanding = []
        if form.reason is None or not form.reason.strip():
            outstanding.append("reason")
        if candidate is None:
            outstanding.insert(0, "origin_v1")
        if form.submitted_result is not None:
            outstanding = []
        return {
            "ok": True,
            "case_id": case_id,
            "status": case["status"],
            "verdict_preview": None if candidate is None else self.derive_verdict(
                case,
                candidate=candidate,
                validation={"ok": True, "state_hash": candidate.content_hash},
                preview={"ok": True},
            ),
            "outstanding": outstanding,
            "next_action": "submit(case_id=...)" if not outstanding else f"set_case(case_id=..., {outstanding[0]}=...)",
        }

    def fill_form(self, case_id: str, *, parser_id: str, reason: str | None = None, limitations: str | None = None) -> dict:
        with session_scope() as session:
            case = case_repository.get_case(session, case_id, for_update=True)
            if case is None:
                return {"ok": False, "error": "taxonomy_case_not_found", "case_id": case_id}
            if case["parser_id"] != parser_id:
                return {"ok": False, "error": "taxonomy_case_scope_forbidden", "case_id": case_id}
            if case["status"] != "open":
                return {"ok": False, "error": "taxonomy_case_already_submitted", "case_id": case_id}
            form = FactoryCaseForm.model_validate(case["form"])
            updates = {
                key: value for key, value in {"reason": reason, "limitations": limitations}.items() if value is not None
            }
            form = form.model_copy(update=updates)
            updated = case_repository.update_form(session, case_id, form)
        return {"ok": updated is not None, "case": updated}

    def submit(
        self,
        case_id: str,
        *,
        candidate: FactorySnapshot,
        validation: dict,
        preview: dict,
    ) -> dict:
        """Submit exactly once under a row lock; save and publication remain later controller actions."""
        if not validation.get("ok") or not preview.get("ok") or validation.get("state_hash") != candidate.content_hash:
            return {"ok": False, "error": "factory_case_validation_required", "case_id": case_id}
        with session_scope() as session:
            case = case_repository.get_case(session, case_id, for_update=True)
            if case is None:
                return {"ok": False, "error": "taxonomy_case_not_found", "case_id": case_id}
            if not candidate.mappings or all(item.parser_id != case["parser_id"] for item in candidate.mappings):
                return {"ok": False, "error": "taxonomy_case_scope_forbidden", "case_id": case_id}
            if case["status"] != "open":
                return {"ok": False, "error": "taxonomy_case_already_submitted", "case_id": case_id}
            form = FactoryCaseForm.model_validate(case["form"])
            if form.reason is None or not form.reason.strip():
                return {"ok": False, "error": "factory_case_form_incomplete", "outstanding": ["reason"]}
            verdict = self.derive_verdict(case, candidate=candidate, validation=validation, preview=preview)
            if verdict["verdict"] == "blocked" and (form.limitations is None or not form.limitations.strip()):
                return {"ok": False, "error": "factory_case_form_incomplete", "outstanding": ["limitations"]}
            result = FactoryCaseResult(
                verdict=verdict["verdict"],
                parser_id=case["parser_id"],
                state_hash=candidate.content_hash,
                reason=form.reason.strip(),
                limitations=[form.limitations.strip()] if form.limitations and form.limitations.strip() else [],
            )
            submitted = form.model_copy(update={"submitted_result": result})
            updated = case_repository.update_form(session, case_id, submitted, status="submitted")
        return {"ok": updated is not None, "case": updated, "result": result.model_dump(mode="json")}

    def attach_saved_draft(self, case_id: str, draft_id: str, *, expected_state_hash: str) -> dict:
        with session_scope() as session:
            case = case_repository.get_case(session, case_id, for_update=True)
            if case is None:
                return {"ok": False, "error": "taxonomy_case_not_found"}
            form = FactoryCaseForm.model_validate(case["form"])
            result = form.submitted_result
            if case["status"] != "submitted" or result is None or result.state_hash != expected_state_hash:
                return {"ok": False, "error": "factory_case_form_incomplete"}
            result = result.model_copy(update={"draft_id": draft_id})
            form = form.model_copy(update={"submitted_result": result})
            updated = case_repository.update_form(session, case_id, form)
        return {"ok": updated is not None, "case": updated}
