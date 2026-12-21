"""Оркестрация формы наблюдения: заведение, слоты, деривация вердикта.

`verdict` — не данные модели: он выводится из фактов (прогон normalize на active
release + наличие черновика относительно base_release). Форма хранит только то,
что знает модель: reason, limitations. Вердикты доменные:
reuse / extend / new_profile / blocked (зеркало парсерной case-form).
"""
from datetime import datetime, timezone
from uuid import uuid4

from normalization_agent.domain.models.case import CaseForm, CaseResult, FieldMetadata, ObservationCase
from normalization_agent.domain.models.coordinated import CoordinatedTransformationPayload
from normalization_agent.domain.models.registry import NormalizationContext, NormalizationSnapshot
from normalization_agent.engine.normalize import normalize
from normalization_agent.services import parser_registry
from normalization_agent.storage import cases as case_repository
from normalization_agent.storage.db import Session as SessionFactory
from normalization_agent.storage.db import engine, session_scope
from normalization_agent.storage.drafts import get_draft
from normalization_agent.storage.feedback import list_feedback
from normalization_agent.storage.releases import load_active, load_release
from parser_agent.domain import RegistrySnapshot

REQUIRED_SLOTS = ("reason",)
DRAFT_VERDICTS = ("extend", "new_profile")


def start_case(parser_id: str, raw: str, context: dict | None = None) -> dict:
    snapshot = load_active()
    parser_snapshot = parser_registry.load_active()
    observation_context = dict(context or {})
    if observation_context.get("reference_time") is None:
        observation_context["reference_time"] = datetime.now(timezone.utc)
    with session_scope() as session:
        return case_repository.create_case(
            session,
            uuid4().hex,
            parser_id,
            raw,
            NormalizationContext.model_validate(observation_context).model_dump(mode="json"),
            snapshot.version,
            parser_snapshot.version,
        )


def get_case(case_id: str) -> dict | None:
    with SessionFactory(engine()) as session:
        return case_repository.get_case(session, case_id)


def pending_draft(case: dict) -> dict | None:
    """Черновик наблюдения, если он ещё не опубликован/отклонён (факт деривации)."""
    form = CaseForm.model_validate(case["form"])
    if form.draft_id is None:
        return None
    draft = get_draft(form.draft_id)
    return draft if draft is not None and draft["status"] == "draft" else None


def fill_form(
    case_id: str,
    *,
    draft_id: str | None = None,
    reason: str | None = None,
    limitations: str | None = None,
    unused_capture_reasons: dict[str, str] | None = None,
    coordinated: bool | None = None,
    coordinated_payload: CoordinatedTransformationPayload | None = None,
    mp_formula: str | None = None,
    parser_scope: str | None = None,
    expected_draft_id: str | None = None,
    check_draft_unchanged: bool = False,
) -> dict:
    """Атомарно меняет слоты под row lock, не теряя параллельные обновления."""
    with session_scope() as session:
        case = case_repository.get_case(session, case_id, for_update=True)
        if case is None:
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        if case["status"] == "submitted":
            return {"ok": False, "error": "case_already_submitted", "case_id": case_id}
        if case["status"] == "stale":
            return {"ok": False, "error": "case_stale", "case_id": case_id}
        form = CaseForm.model_validate(case["form"])
        coordinated_update = coordinated is not None or coordinated_payload is not None
        if (coordinated_update or form.coordinated) and parser_scope is not None and case["parser_id"] != parser_scope:
            return {
                "ok": False,
                "error": "coordinated_parser_scope_forbidden",
                "expected_parser_id": parser_scope,
                "actual_parser_id": case["parser_id"],
            }
        next_coordinated = form.coordinated if coordinated is None else coordinated
        if coordinated_payload is not None and not next_coordinated:
            return {"ok": False, "error": "coordinated_payload_forbidden"}
        if coordinated is False and form.coordinated_payload is not None:
            return {"ok": False, "error": "coordinated_payload_forbidden"}
        if check_draft_unchanged and form.draft_id != expected_draft_id:
            return {
                "ok": False,
                "error": "case_draft_changed",
                "expected_draft_id": expected_draft_id,
                "actual_draft_id": form.draft_id,
                "recovery": "Продолжи от actual_draft_id и повтори минимальное изменение",
            }
        if draft_id is not None and get_draft(draft_id) is None:
            return {"ok": False, "error": "normalization_draft_not_found", "draft_id": draft_id}
        updates = {
            key: value
            for key, value in {
                "draft_id": draft_id,
                "reason": reason,
                "limitations": limitations,
                "unused_capture_reasons": unused_capture_reasons,
                "coordinated": coordinated,
                "coordinated_payload": coordinated_payload,
                "mp_formula": mp_formula,
            }.items()
            if value is not None
        }
        try:
            form = CaseForm.model_validate({**form.model_dump(mode="json"), **updates})
        except ValueError as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        updated = case_repository.update_form(session, case_id, form.model_dump(mode="json"))
    if updated is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    return {"ok": True, "case": updated}


def attach_draft(
    case_id: str,
    draft_id: str,
    *,
    expected_draft_id: str | None = None,
    check_draft_unchanged: bool = False,
) -> dict:
    return fill_form(
        case_id,
        draft_id=draft_id,
        expected_draft_id=expected_draft_id,
        check_draft_unchanged=check_draft_unchanged,
    )


def derive_verdict(
    case: dict,
    *,
    candidate: NormalizationSnapshot | None = None,
    active: NormalizationSnapshot | None = None,
    base: NormalizationSnapshot | None = None,
    parser_snapshot: RegistrySnapshot | None = None,
) -> dict:
    """Вердикт из persisted draft либо явно переданного unsaved candidate, не из текста модели."""
    active = load_active() if active is None else active
    snapshot = candidate if candidate is not None else active
    parser_snapshot = parser_registry.load_active() if parser_snapshot is None else parser_snapshot
    result = normalize(parser_snapshot, snapshot, case["parser_id"], case["raw"], case["context"])
    candidate_changed = candidate is not None and candidate.content_hash() != active.content_hash()
    if pending_draft(case) is not None or candidate_changed:
        base = load_release(case["base_release"]) if base is None else base
        had_profile = base is not None and any(
            item.parser_id == case["parser_id"] for item in base.normalization_profiles
        )
        verdict = "extend" if had_profile else "new_profile"
    elif result.ok:
        verdict = "reuse"
    else:
        verdict = "blocked"
    return {
        "verdict": verdict,
        "parser_id": case["parser_id"],
        "normalize_errors": result.errors,
    }


def build_result(case: dict, *, candidate: NormalizationSnapshot | None = None) -> CaseResult:
    """Итог из attached draft либо controller-only unsaved candidate, не из чужого active release."""
    draft = pending_draft(case)
    effective_candidate = draft["snapshot"] if draft is not None else candidate
    verdict = derive_verdict(case, candidate=effective_candidate)
    snapshot = effective_candidate if effective_candidate is not None else load_active()
    result = normalize(
        parser_registry.load_active(), snapshot, case["parser_id"], case["raw"], case["context"],
    )
    blocking = [
        item["id"] for item in list_feedback("open")
        if item["blocking"]
    ] if verdict["verdict"] == "blocked" else []
    field_metadata = {
        name: FieldMetadata(
            type=field.type,
            description=field.description,
            description_en=field.description_en,
        )
        for name in result.normalized
        for field in snapshot.normalization_fields
        if field.name == name
    }
    form = CaseForm.model_validate(case["form"])
    return CaseResult(
        verdict=verdict["verdict"],
        parser_id=case["parser_id"],
        normalization_release=load_active().version,
        draft_id=None if draft is None else draft["draft_id"],
        normalized=result.normalized,
        field_metadata=field_metadata,
        unused_capture_reasons=form.unused_capture_reasons or {},
        blocking_feedback_ids=blocking,
    )


def _form_progress(case: dict, form: CaseForm, verdict: dict) -> tuple[dict, list[str]]:
    filled = {
        "reason": bool((form.reason or "").strip()),
        "draft": pending_draft(case) is not None,
    }
    outstanding = [slot for slot in REQUIRED_SLOTS if not filled[slot]]
    if verdict["verdict"] in DRAFT_VERDICTS and not filled["draft"]:
        outstanding.append("draft")
    if form.coordinated:
        filled["coordinated_payload"] = form.coordinated_payload is not None
        if not filled["coordinated_payload"]:
            outstanding.append("coordinated_payload")
        filled["mp_formula"] = bool((form.mp_formula or "").strip())
        if not filled["mp_formula"]:
            outstanding.append("mp_formula")
    return filled, outstanding


def _draft_summary(draft: dict | None) -> dict | None:
    if draft is None:
        return None
    return {
        "draft_id": draft["draft_id"],
        "base_release": draft["base_release"],
        "parser_release": draft["parser_release"],
        "status": draft["status"],
        "state_hash": draft["snapshot"].content_hash(),
    }


def workspace_summary(
    case: dict,
    form: CaseForm,
    verdict: dict | None = None,
    outstanding: list[str] | None = None,
) -> dict:
    """Персистентный workspace: active release либо фактически приложенный draft.

    Несохранённая work сессии сюда не попадает: её checkpoint добавляет отдельно
    со статусом ``unsaved``. Поэтому публичный case_status не выдаёт active hash
    за состояние черновика и не придумывает новый verdict по неперсистентным данным.
    """
    verdict = verdict if verdict is not None else derive_verdict(case)
    if outstanding is None:
        _, outstanding = _form_progress(case, form, verdict)
    attached = get_draft(form.draft_id) if form.draft_id else None
    working = attached if attached is not None and attached["status"] == "draft" else None
    published = attached if attached is not None and attached["status"] == "published" else None
    current = working["snapshot"] if working is not None else load_active()
    return {
        "parser_id": case["parser_id"],
        "parser_release": case["parser_release"],
        "base_release": case["base_release"],
        "state_hash": current.content_hash(),
        "verdict": verdict["verdict"],
        "outstanding": list(outstanding),
        "working_draft": _draft_summary(working),
        "published_draft": _draft_summary(published),
    }


def case_status(case_id: str) -> dict:
    """Заполненность формы и workspace только из персистентных фактов."""
    case = get_case(case_id)
    if case is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    form = CaseForm.model_validate(case["form"])
    verdict = derive_verdict(case)
    filled, outstanding = _form_progress(case, form, verdict)
    slot = outstanding[0] if outstanding else None
    if slot == "draft":
        next_action = f"set_case(case_id='{case_id}', draft_id=...)"
    elif slot is not None:
        next_action = f"set_case(case_id='{case_id}', {slot}=...)"
    else:
        next_action = f"submit(case_id='{case_id}')"
    return {
        "ok": True,
        "case_id": case_id,
        "status": case["status"],
        "verdict_preview": verdict,
        "filled": filled,
        "outstanding": outstanding,
        "next_action": next_action,
        "workspace": workspace_summary(case, form, verdict, outstanding),
    }


def cleanup_stale_cases() -> dict:
    """GC забытых open-case: наблюдение с устаревшей базой закрывается, как stale-draft."""
    snapshot = load_active()
    parser_snapshot = parser_registry.load_active()
    with session_scope() as session:
        closed = case_repository.close_stale(session, snapshot.version, parser_snapshot.version)
    return {"ok": True, "closed": closed}


def mark_submitted(
    case_id: str,
    result: CaseResult,
    *,
    expected_draft_id: str | None = None,
    check_draft_unchanged: bool = False,
) -> dict:
    with session_scope() as session:
        case = case_repository.get_case(session, case_id, for_update=True)
        if case is None:
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        if case["status"] == "submitted":
            return {"ok": False, "error": "case_already_submitted", "case_id": case_id}
        if case["status"] == "stale":
            return {"ok": False, "error": "case_stale", "case_id": case_id}
        form = CaseForm.model_validate(case["form"])
        if form.coordinated and form.coordinated_payload is None:
            return {
                "ok": False,
                "error": "coordinated_payload_required",
                "case_id": case_id,
                "outstanding": ["coordinated_payload"],
            }
        if form.coordinated and not (form.mp_formula or "").strip():
            return {
                "ok": False,
                "error": "coordinated_payload_required",
                "case_id": case_id,
                "outstanding": ["mp_formula"],
            }
        if check_draft_unchanged and form.draft_id != expected_draft_id:
            return {
                "ok": False,
                "error": "case_draft_changed",
                "expected_draft_id": expected_draft_id,
                "actual_draft_id": form.draft_id,
                "recovery": "Продолжи от actual_draft_id и повтори минимальное изменение",
            }
        form = form.model_copy(update={"submitted_result": result})
        # Инвариант проверяется до записи, пока case row lock удерживается этой транзакцией.
        ObservationCase.model_validate({
            key: case[key]
            for key in ("case_id", "parser_id", "raw", "base_release", "parser_release")
        } | {
            "context": case["context"],
            "status": "submitted",
            "form": form.model_dump(),
        })
        updated = case_repository.update_form(
            session, case_id, form.model_dump(mode="json"), status="submitted",
        )
    if updated is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    return {"ok": True, "case": updated}


def attach_research(case_id: str, research_id: int) -> dict:
    with session_scope() as session:
        updated = case_repository.update_form(session, case_id, None, research_id=research_id)
    return {"ok": updated is not None, "case": updated}


def case_was_submitted(case_id: str, result: CaseResult) -> bool:
    case = get_case(case_id)
    return (
        case is not None
        and case["status"] == "submitted"
        and case["form"].get("submitted_result") == result.model_dump(mode="json")
    )
