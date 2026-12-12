import json

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.errors import GraphRecursionError
from pydantic import ValidationError

from normalization_agent.agent.middleware import NormalizationMetricsMiddleware, handle_normalization_tool_errors
from normalization_agent.agent.prompts import NORMALIZATION_PROMPT
from normalization_agent.domain.models.response import NormalizationResponse
from normalization_agent.agent.session import NormalizationSession
from normalization_agent.agent.tools import build_tools
from normalization_agent.agent.validation import completion_recovery, final_content, parse_response, validation_recovery
from normalization_agent.engine.validate import validate_normalization
from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.agent.text import text_content
from normalization_agent.services.workbench import preview
from parser_agent.agent.metrics import make_model_metrics, record_model_metrics
from parser_agent.domain import RegistrySnapshot


MAX_COMPLETION_ATTEMPTS = 3


def run_suggest(
    message: str,
    raw: str,
    parser_id: str,
    work: dict,
    parser_snapshot: RegistrySnapshot | None = None,
    normalization_snapshot: NormalizationSnapshot | None = None,
    context: dict | None = None,
    allow_save: bool = False,
    allow_publish: bool = False,
    agent_factory=None,
    model_factory=None,
    recursion_limit: int = 100,
    system_prompt: str = NORMALIZATION_PROMPT,
    case_id: str | None = None,
) -> dict:
    if parser_snapshot is None:
        from parser_agent.services import runtime as registry_storage
        parser_snapshot = registry_storage.load_active()
    if normalization_snapshot is None:
        from normalization_agent.storage.releases import load_active
        normalization_snapshot = load_active()
    session = NormalizationSession(message, raw, parser_id, work, parser_snapshot, normalization_snapshot)
    session.allow_save = allow_save
    tools = build_tools(session)
    metrics = make_model_metrics()
    schema = json.dumps(NormalizationResponse.model_json_schema(), ensure_ascii=False)
    agent = agent_factory(
        model_factory(),
        tools=tools,
        system_prompt=system_prompt + "\n\nFinal response schema:\n" + schema,
        middleware=[handle_normalization_tool_errors, NormalizationMetricsMiddleware(metrics)],
    )
    payload = {
        "task": message,
        "raw": raw,
        "parser_id": parser_id,
        "context": context or {},
        "save_allowed": allow_save,
        "publish_allowed": allow_publish,
        "available_profile": bool(session.work.get("normalization_profiles")),
    }
    if case_id is not None:
        # открытое наблюдение: модель ведёт форму (set_case), итог собирает код после валидного сейва
        payload["case_id"] = case_id
        system_prompt = system_prompt + (
            f"\n\nObservation case {case_id} is open for this run: keep its form current with "
            "set_case (reason, limitations) and finish by calling submit(case_id). The verdict is "
            "derived by code from facts - do not fabricate it."
        )
    messages = [HumanMessage(content=json.dumps(payload, ensure_ascii=False))]
    response_data = None
    content = ""
    preview_result = None
    validation_result = None
    completion_error = None
    budget_exceeded = False
    completion_attempts = 0
    final_state = None

    for attempt in range(1, MAX_COMPLETION_ATTEMPTS + 1):
        completion_attempts = attempt
        if metrics["model_calls"] >= recursion_limit:
            budget_exceeded = True
            completion_error = "agent_model_call_limit"
            break
        try:
            final_state = agent.invoke(
                {"messages": messages},
                config={"recursion_limit": recursion_limit},
            )
        except GraphRecursionError:
            budget_exceeded = True
            completion_error = "agent_recursion_limit"
            session.report(
                "validation_loop",
                "Normalizer достиг явного ReAct recursion limit",
                "normalization_agent",
                "agent_recursion_limit",
                "Использовать атомарный upsert_definitions, сократить повторные preview или оставить разработчику минимальный repro.",
            )
            break
        messages = final_state["messages"]
        content = final_content(messages)
        try:
            candidate_response = parse_response(content)
        except ValidationError as error:
            completion_error = "invalid_structured_response"
            messages = [*messages, HumanMessage(content=validation_recovery(error))]
            continue
        if candidate_response.parser_id != parser_id:
            completion_error = "parser_scope_forbidden"
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "NormalizationResponse must reference exactly the scoped parser_id.",
                expected=parser_id,
                actual=candidate_response.parser_id,
            ))]
            continue
        if candidate_response.decision == "blocked":
            response_data = candidate_response
            break
        try:
            actual_hash = session.candidate().content_hash()
        except Exception as error:
            completion_error = "invalid_work"
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "Fix the local work, run validate_draft and return the new state_hash.",
                error=f"{type(error).__name__}: {error}",
            ))]
            continue
        if candidate_response.state_hash != actual_hash:
            completion_error = "state_hash_mismatch"
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "Run validate_draft for the current work and return its exact state_hash; do not describe future actions.",
                actual_state_hash=actual_hash,
                received_state_hash=candidate_response.state_hash,
            ))]
            continue
        validation_result = session.validate()
        preview_result = session.preview(raw, context)
        if not validation_result["ok"] or not preview_result["ok"]:
            completion_error = "normalization_validation_failed"
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "Repair the current work and Evidence, run validate_draft again and return the new state_hash.",
                issues=validation_result["issues"],
                preview_errors=preview_result["errors"],
            ))]
            continue
        if case_id is not None:
            # протокол case-form: валидный ответ принимается только когда наблюдение закрыто submit-ом
            from normalization_agent.services import cases as case_service
            open_case = case_service.get_case(case_id)
            if open_case is not None and open_case["status"] != "submitted":
                completion_error = "case_form_incomplete"
                messages = [*messages, HumanMessage(content=completion_recovery(
                    "case_form_incomplete",
                    "Call submit(case_id) first - it stores the session draft and derives the verdict from facts. "
                    "If it reports missing slots, fill them with set_case and submit again. "
                    "Only then return the final response.",
                    case_id=case_id,
                ))]
                continue
        response_data = candidate_response
        break

    if metrics["model_calls"] == 0 and final_state is not None:
        for item in final_state["messages"]:
            if isinstance(item, AIMessage):
                record_model_metrics(metrics, item)
    if preview_result is None:
        preview_result = preview(parser_snapshot, normalization_snapshot, session.work, parser_id, raw, context)
    candidate = session.candidate()
    normalization_issues = validate_normalization(parser_snapshot, candidate)
    if validation_result is None:
        validation_result = session.last_full_validation or {
            "ok": False,
            "issues": [{"kind": "validation", "error": completion_error or "full_validation_required"}],
        }
    accepted = response_data is not None and response_data.decision != "blocked"
    valid = accepted and not budget_exceeded and preview_result["ok"] and not normalization_issues and validation_result["ok"]
    if allow_publish and not allow_save:
        valid = False
        completion_error = "publish_requires_save"
    draft_result = None
    if valid and allow_save:
        from normalization_agent.storage.releases import load_active
        if session.saved_drafts:
            # submit уже мог сохранить черновик этой сессии - второй save не нужен
            draft_result = {"ok": True, "draft_id": sorted(session.saved_drafts)[0]}
        elif session.candidate().content_hash() != load_active().content_hash():
            draft_result = session.save(True)
        else:
            # reuse без изменений относительно active release: черновик не заводим
            draft_result = {"ok": True, "draft_id": None}
        if not draft_result.get("ok"):
            valid = False
            completion_error = "normalization_draft_not_created"
        elif allow_publish:
            if draft_result.get("draft_id"):
                publish_result = session.publish(draft_result["draft_id"], True)
                if not publish_result.get("ok"):
                    valid = False
                    completion_error = "normalization_release_not_published"
            else:
                # черновика нет, а active release уже равен содержимому: публикация == unchanged
                session.publish_result = {
                    "ok": True,
                    "status": "unchanged",
                    "version": load_active().version,
                    "issues": [],
                }

    observation = None
    if case_id is not None:
        # ритуал наблюдения кодом: приложить сохранённый черновик и собрать вердикт
        from normalization_agent.services import cases as case_service
        if valid and draft_result is not None and draft_result.get("ok"):
            # safety net: submit модели мог не случиться; открытую заполненную форму закрывает код
            case = case_service.get_case(case_id)
            if case is not None and case["status"] != "submitted":
                if draft_result.get("draft_id"):
                    case_service.attach_draft(case_id, draft_result["draft_id"])
                # вердикт собирается только из заполненной формы: незакрытые слоты оставляют case открытым
                if not case_service.case_status(case_id)["outstanding"]:
                    case_service.mark_submitted(case_id, case_service.build_result(case_service.get_case(case_id)))
        observation = case_service.get_case(case_id)
    if response_data is not None and response_data.decision == "blocked":
        completion_error = "research_blocked"
    result = {
        "ok": valid,
        "text": text_content(response_data.reason if response_data is not None else content),
        "response": response_data.model_dump(mode="json") if response_data is not None else None,
        "error": None if valid else completion_error,
        "case": observation,
        "budget": {"recursion_limit": recursion_limit, "exceeded": budget_exceeded},
        "completion_attempts": completion_attempts,
        "preview": preview_result,
        "validation": {
            "ok": validation_result["ok"] and not normalization_issues,
            "state_hash": validation_result.get("state_hash"),
            "issues": [*validation_result["issues"], *normalization_issues],
        },
        "changes": session.changes,
        "model_metrics": metrics,
    }
    if session.changes:
        result["work"] = session.work
    if session.draft_result is not None:
        result["draft"] = session.draft_result
    if session.publish_result is not None:
        result["publish"] = session.publish_result
    return result
