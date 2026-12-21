import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from pydantic import ValidationError

from agent_core.compaction import compaction_middleware
from normalization_agent.agent.checkpoint import checkpoint_middleware
from normalization_agent.agent.middleware import NormalizationMetricsMiddleware, handle_normalization_tool_errors
from normalization_agent.agent.modes import TargetMode, validate_mp_arguments
from normalization_agent.agent.limits import agent_limits, check_agent_limits, compaction_settings
from normalization_agent.agent.prompts import observation_prompt, system_prompt as build_system_prompt
from normalization_agent.agent.session import NormalizationSession
from normalization_agent.agent.tools import build_tools
from normalization_agent.agent.validation import completion_recovery, final_content, parse_response, validation_recovery
from normalization_agent.engine.validate import validate_normalization
from normalization_agent.domain.models.registry import NormalizationContext, NormalizationSnapshot
from normalization_agent.domain.models.response import NormalizationResponse
from normalization_agent.agent.text import text_content
from normalization_agent.services.workbench import preview
from normalization_agent.storage.feedback import resolve_recovered, runner_problem
from agent_core.metrics import make_model_metrics, record_model_metrics
from agent_core.trajectory import TrajectoryRecorder
from parser_agent.domain import RegistrySnapshot


MAX_COMPLETION_ATTEMPTS = 3


@dataclass
class _RunState:
    tool_calls: int = 0
    pending_tool_operations: dict[str, tuple[str, str]] = field(default_factory=dict)
    failed_tool_operations: dict[str, int] = field(default_factory=dict)
    notified_tool_operations: set[str] = field(default_factory=set)
    mutation_generation: int = 0
    pending_correction: str | None = None
    submit_succeeded: bool = False
    submit_candidate_hash: str | None = None
    submitted_result: dict | None = None


def _tool_payload(message: ToolMessage) -> dict:
    content = message.content if isinstance(message.content, str) else json.dumps(message.content, default=str)
    try:
        payload = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _guard_repeated_failure(state: _RunState, mutating: set[str], name: str, signature: str) -> None:
    """Повтор провала с теми же аргументами — коррективный сигнал модели.

    Убивать прогон вправе только повтор МУТИРУЮЩЕЙ операции (mutates — метаданные
    инструмента): провал read-only — диагностические данные, а не отказ агента.
    """
    generation = state.failed_tool_operations.get(signature)
    if generation != state.mutation_generation:
        state.failed_tool_operations[signature] = state.mutation_generation
        state.notified_tool_operations.discard(signature)
        return
    if name in mutating and signature in state.notified_tool_operations:
        raise RuntimeError("repeated_failed_tool_operation")
    state.notified_tool_operations.add(signature)
    state.pending_correction = (
        f"Повторный вызов {name} с теми же аргументами снова завершился ошибкой. "
        "Измени аргументы, используй другой инструмент или зафиксируй ограничение через feedback."
    )


def _handle_tool_result(message: ToolMessage, state: _RunState, mutating: set[str]) -> None:
    operation = state.pending_tool_operations.pop(message.tool_call_id, None)
    payload = _tool_payload(message)
    failed = (
        getattr(message, "status", None) == "error"
        or payload.get("ok") is False
        or payload.get("error") is not None
    )
    if operation is None:
        return
    name, signature = operation
    if name == "submit" and not failed:
        state.submit_succeeded = True
        state.submit_candidate_hash = payload.get("candidate_hash")
        state.submitted_result = (payload.get("case") or {}).get("form", {}).get("submitted_result")
    if failed:
        _guard_repeated_failure(state, mutating, name, signature)
    else:
        state.failed_tool_operations.pop(signature, None)
        state.notified_tool_operations.discard(signature)
        if name in mutating:
            state.mutation_generation += 1


def _scan_tool_messages(messages: list, state: _RunState, mutating: set[str]) -> None:
    """Все ToolMessage прогона учитываются, включая параллельные вызовы."""
    for message in messages:
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                state.tool_calls += 1
                state.pending_tool_operations[call["id"] or ""] = (call["name"], json.dumps({
                    "name": call["name"],
                    "args": call["args"],
                }, sort_keys=True, default=str))
        elif isinstance(message, ToolMessage):
            _handle_tool_result(message, state, mutating)


def _report_runner(
    runner_feedback_ids: list[int],
    code: str,
    message: str,
    recovery: str,
    raw: str,
    details: dict | None = None,
) -> None:
    """Раннер-гейт зафиксировал провал: blocking-фидбек; принятый ответ замкнёт resolve_recovered."""
    reported = runner_problem(code, message, recovery, evidence=[raw], details=details)
    runner_feedback_ids.append(reported["id"])


def _recover_partial_messages(agent, config: dict, trajectory: TrajectoryRecorder | None) -> int:
    """После GraphRecursionError сообщения в исключение не приезжают.

    Боевой кросс-агент smoke (2026-12) показал слепую трассу на kill: ни одного
    message-события. Partial-история достаётся из checkpointer прод-агента
    (InMemorySaver, thread на прогон); fake-агенты тестов без checkpointer
    остаются no-op — контракт invoke не меняется.
    """
    if getattr(agent, "checkpointer", None) is None:
        return 0
    try:
        snapshot = agent.get_state(config)
    except Exception:
        return 0
    partial = (snapshot.values or {}).get("messages") or []
    if trajectory is not None:
        for item in partial:
            trajectory.record_message("agent", item)
        trajectory.record("recursion_partial_recovered", messages=len(partial))
    return len(partial)


def _limits_stop(metrics: dict, tool_calls: int, started: float, limits: dict) -> str | None:
    try:
        check_agent_limits(metrics, tool_calls, started, limits)
    except RuntimeError as error:
        return str(error)
    return None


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
    *,
    agent_factory: Callable[..., Any],
    model_factory: Callable[[], Any],
    recursion_limit: int = 100,
    system_prompt: str | None = None,
    case_id: str | None = None,
    checkpoint_interval: int = 10,
    trajectory: TrajectoryRecorder | None = None,
    target_mode: TargetMode = "native",
    mp_formula: str | None = None,
    mp_task: str | None = None,
) -> dict:
    validate_mp_arguments(target_mode, mp_formula=mp_formula, mp_task=mp_task)
    context = NormalizationContext.model_validate(context or {}).model_dump(mode="json")
    if parser_snapshot is None:
        from parser_agent.services import runtime as registry_storage
        parser_snapshot = registry_storage.load_active()
    if normalization_snapshot is None:
        from normalization_agent.storage.releases import load_active
        normalization_snapshot = load_active()
    initial_case_draft_id = None
    if mp_formula is not None and case_id is None:
        raise ValueError("invalid_tool_arguments")
    if case_id is not None:
        from normalization_agent.services import cases as case_service
        initial_case = case_service.get_case(case_id)
        if initial_case is None:
            raise ValueError("case_not_found")
        if initial_case["parser_id"] != parser_id or initial_case["raw"] != raw:
            raise ValueError("case_scope_mismatch")
        # The persisted case is authoritative for the observation context as well as parser/RAW.
        context = initial_case["context"]
        initial_case_draft_id = initial_case["form"].get("draft_id")
        if target_mode == "coordinated":
            marked = case_service.fill_form(case_id, coordinated=True, parser_scope=parser_id)
            if not marked.get("ok"):
                raise ValueError("invalid_tool_arguments")
        if mp_formula is not None:
            attached = case_service.fill_form(case_id, mp_formula=mp_formula, parser_scope=parser_id)
            if not attached.get("ok"):
                raise ValueError("invalid_tool_arguments")
    session = NormalizationSession(
        message, raw, parser_id, work, parser_snapshot, normalization_snapshot,
        allow_save=allow_save, case_id=case_id,
    )
    tools = build_tools(session, include_case_tools=case_id is not None, target_mode=target_mode)
    mutating_tools = {tool.name for tool in tools if getattr(tool, "mutates", False)}
    metrics = make_model_metrics()

    def _on_compaction(folds: int) -> None:
        if trajectory is not None:
            trajectory.record("compaction", folded=folds)

    def _on_checkpoint(payload: dict) -> None:
        # invoke не потребляет custom stream: событие пишется напрямую, как compaction.
        if trajectory is not None:
            trajectory.record("trajectory_checkpoint", **payload)

    def _checkpoint_status(observed_case_id: str) -> dict:
        from normalization_agent.services import cases as case_service

        status = case_service.case_status(observed_case_id)
        workspace = status.get("workspace")
        if not status.get("ok") or workspace is None:
            return status
        candidate = session.candidate()
        candidate_hash = candidate.content_hash()
        if candidate_hash != workspace["state_hash"]:
            # Candidate — факт work сессии: verdict и hash деририруются от него кодом,
            # а persisted case_status при этом остаётся неизменным.
            case = case_service.get_case(observed_case_id)
            if case is not None:
                derived = case_service.derive_verdict(case, candidate=candidate)
                status["verdict_preview"] = derived
                workspace["verdict"] = derived["verdict"]
            workspace["state_hash"] = candidate_hash
            workspace["working_draft"] = {
                "draft_id": None,
                "base_release": workspace["base_release"],
                "parser_release": workspace["parser_release"],
                "status": "unsaved",
                "state_hash": candidate_hash,
            }
        return status

    def terminal_submission() -> NormalizationResponse | None:
        """Accept only this run's successful submit with current validation and replay evidence."""
        if case_id is None or not run_state.submit_succeeded:
            return None
        from normalization_agent.services import cases as case_service

        submitted_case = case_service.get_case(case_id)
        submitted_result = None if submitted_case is None else submitted_case["form"].get("submitted_result")
        candidate_hash = session.candidate().content_hash()
        validation = session.last_full_validation
        form = {} if submitted_case is None else submitted_case["form"]
        preview_result = session.preview(raw, context)
        reasons = form.get("unused_capture_reasons") or {}
        missing_reasons = sorted(
            name for name in (preview_result.get("unused_captures") or {})
            if not str(reasons.get(name, "")).strip()
        )
        if (
            submitted_case is None
            or submitted_case["status"] != "submitted"
            or submitted_result is None
            or submitted_result != run_state.submitted_result
            or submitted_result.get("parser_id") != parser_id
            or run_state.submit_candidate_hash != candidate_hash
            or validation is None
            or not validation.get("ok")
            or validation.get("state_hash") != candidate_hash
            or not preview_result.get("ok")
            or missing_reasons
        ):
            return None
        limitations = form.get("limitations")
        return NormalizationResponse(
            decision=submitted_result["verdict"],
            parser_id=parser_id,
            reason=form.get("reason") or submitted_result["verdict"],
            state_hash=candidate_hash,
            limitations=[limitations] if limitations else [],
            unused_capture_reasons=submitted_result.get("unused_capture_reasons", {}),
        )

    compaction = compaction_settings()
    agent = agent_factory(
        model_factory(),
        tools=tools,
        system_prompt=system_prompt if system_prompt is not None else build_system_prompt(target_mode),
        middleware=[
            handle_normalization_tool_errors,
            NormalizationMetricsMiddleware(metrics),
            checkpoint_middleware(
                interval=checkpoint_interval,
                status_provider=_checkpoint_status if case_id is not None else None,
                on_checkpoint=_on_checkpoint,
            ),
            compaction_middleware(
                compaction["keep_rounds"], compaction["preview_chars"], on_fold=_on_compaction, fold_calls=True,
            ),
        ],
    )
    # единая точка сборки промпта: case-протокол и untrusted RAW идут модели явно,
    # а не допиской в system_prompt после создания агента
    messages = [HumanMessage(content=observation_prompt(
        message,
        raw,
        parser_id,
        context=context or {},
        save_allowed=allow_save,
        publish_allowed=allow_publish,
        available_profile=bool(session.work.get("normalization_profiles")),
        case_id=case_id,
        target_mode=target_mode,
        mp_formula=mp_formula,
        mp_task=mp_task,
    ))]
    if trajectory is not None:
        trajectory.record("step_start", parser_id=parser_id, case_id=case_id)
    response_data = None
    content = ""
    preview_result = None
    validation_result = None
    completion_error = None
    budget_exceeded = False
    completion_attempts = 0
    final_state = None
    run_state = _RunState()
    runner_feedback_ids: list[int] = []
    scanned = len(messages)
    limits = agent_limits()
    started = time.monotonic()

    for attempt in range(1, MAX_COMPLETION_ATTEMPTS + 1):
        completion_attempts = attempt
        exceeded = _limits_stop(metrics, run_state.tool_calls, started, limits)
        if exceeded is not None:
            budget_exceeded = True
            completion_error = exceeded
            _report_runner(
                runner_feedback_ids, exceeded,
                "Бюджет цикла нормализации исчерпан.",
                "Частичный результат лучше зависшего: зафиксируй feedback или blocked.",
                raw, {"model_calls": metrics["model_calls"], "tool_calls": run_state.tool_calls},
            )
            break
        config: dict = {"recursion_limit": recursion_limit}
        if getattr(agent, "checkpointer", None) is not None:
            # thread на attempt: recovery-after-kill читает partial этого же прогона,
            # а completion-attempts не наследуют канал друг друга
            config["configurable"] = {"thread_id": f"normalization-{uuid4().hex}"}
        try:
            final_state = agent.invoke({"messages": messages}, config=config)
        except GraphRecursionError:
            budget_exceeded = True
            completion_error = "agent_recursion_limit"
            recovered = _recover_partial_messages(agent, config, trajectory)
            if trajectory is not None:
                trajectory.record("recursion_stop", recursion_limit=recursion_limit, recovered_messages=recovered)
            session.report(
                "validation_loop",
                "Normalizer достиг явного ReAct recursion limit",
                "normalization_agent",
                "agent_recursion_limit",
                "Использовать атомарный upsert_definitions, сократить повторные preview или оставить разработчику минимальный repro.",
            )
            break
        messages = final_state["messages"]
        if trajectory is not None:
            for item in messages[scanned:]:
                trajectory.record_message("agent", item)
        try:
            _scan_tool_messages(messages[scanned:], run_state, mutating_tools)
        except RuntimeError as error:
            completion_error = str(error)
            _report_runner(
                runner_feedback_ids, completion_error,
                "Цикл нормализации остановлен: мутирующая операция с теми же аргументами провалилась повторно.",
                "Измени аргументы, используй другой инструмент или зафиксируй ограничение через feedback.",
                raw,
            )
            break
        scanned = len(messages)
        exceeded = _limits_stop(metrics, run_state.tool_calls, started, limits)
        if exceeded is not None:
            budget_exceeded = True
            completion_error = exceeded
            _report_runner(
                runner_feedback_ids, exceeded,
                "Бюджет цикла нормализации исчерпан по ходу прогона.",
                "Частичный результат лучше зависшего: зафиксируй feedback или blocked.",
                raw, {"model_calls": metrics["model_calls"], "tool_calls": run_state.tool_calls},
            )
            break
        response_data = terminal_submission()
        if response_data is not None:
            completion_error = None
            validation_result = session.last_full_validation
            preview_result = session.preview(raw, context)
            resolve_recovered(runner_feedback_ids, "Validated terminal submit accepted without another model call.")
            break
        if run_state.submit_succeeded:
            completion_error = (
                "case_draft_changed"
                if run_state.submit_candidate_hash != session.candidate().content_hash()
                else "case_form_incomplete"
            )
            _report_runner(
                runner_feedback_ids, completion_error,
                "Submitted case no longer matches the validated terminal candidate.",
                "Do not reuse an old submit after changing work; restart with a fresh case.",
                raw, {"case_id": case_id, "submitted_candidate_hash": run_state.submit_candidate_hash},
            )
            break
        if run_state.pending_correction is not None:
            # коррекция guard'а важнее ответа модели: прогон ещё не чист (урок парсера, kill-guard)
            messages = [*messages, HumanMessage(content=run_state.pending_correction)]
            run_state.pending_correction = None
            continue
        content = final_content(messages)
        try:
            candidate_response = parse_response(content)
        except ValidationError as error:
            completion_error = "invalid_structured_response"
            _report_runner(
                runner_feedback_ids, completion_error,
                "Normalization-агент вернул NormalizationResponse вне схемы.",
                "Исправь только финальный NormalizationResponse без markdown и пояснений.",
                raw, {"validation_errors": str(error)},
            )
            messages = [*messages, HumanMessage(content=validation_recovery(error))]
            continue
        if candidate_response.parser_id != parser_id:
            completion_error = "parser_scope_forbidden"
            _report_runner(
                runner_feedback_ids, completion_error,
                "Ответ ссылается не на scoped parser_id.",
                "NormalizationResponse должен ссылаться ровно на scoped parser_id.",
                raw, {"expected": parser_id, "actual": candidate_response.parser_id},
            )
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "NormalizationResponse must reference exactly the scoped parser_id.",
                expected=parser_id,
                actual=candidate_response.parser_id,
            ))]
            continue
        try:
            candidate = session.candidate()
            actual_hash = candidate.content_hash()
        except Exception as error:
            completion_error = "invalid_work"
            _report_runner(
                runner_feedback_ids, completion_error,
                "Локальная work не собирается в валидный снапшот.",
                "Исправь локальную work, прогони validate_draft и верни новый state_hash.",
                raw, {"error": f"{type(error).__name__}: {error}"},
            )
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "Fix the local work, run validate_draft and return the new state_hash.",
                error_detail=f"{type(error).__name__}: {error}",
            ))]
            continue
        from normalization_agent.services import cases as case_service
        if case_id is None:
            derived = case_service.derive_verdict(
                {
                    "parser_id": parser_id,
                    "raw": raw,
                    "context": context,
                    "base_release": normalization_snapshot.version,
                    "form": {},
                },
                candidate=candidate,
                active=normalization_snapshot,
                base=normalization_snapshot,
                parser_snapshot=parser_snapshot,
            )
        else:
            observed_case = case_service.get_case(case_id)
            if observed_case is None:
                completion_error = "case_not_found"
                _report_runner(
                    runner_feedback_ids, completion_error,
                    "Controller-bound case disappeared during the run.",
                    "Start a new observation; do not substitute another case_id.",
                    raw, {"case_id": case_id},
                )
                messages = [*messages, HumanMessage(content=completion_recovery(
                    completion_error,
                    "The controller-bound case no longer exists; do not substitute another case_id.",
                    case_id=case_id,
                ))]
                continue
            derived = case_service.derive_verdict(
                observed_case, candidate=candidate, parser_snapshot=parser_snapshot,
            )
        expected_decision = derived["verdict"]
        if candidate_response.decision != expected_decision:
            completion_error = "decision_mismatch"
            _report_runner(
                runner_feedback_ids, completion_error,
                "NormalizationResponse decision расходится с кодовой деривацией.",
                "Верни decision, выведенный кодом из base/candidate/facts; не выбирай verdict текстом.",
                raw, {"expected_decision": expected_decision, "actual_decision": candidate_response.decision},
            )
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "Return the decision derived from the current base, candidate and normalization facts.",
                expected_decision=expected_decision,
                actual_decision=candidate_response.decision,
            ))]
            continue
        if candidate_response.decision == "blocked":
            resolve_recovered(runner_feedback_ids, "Blocked decision matches the code-derived normalization facts.")
            response_data = candidate_response
            break
        if candidate_response.state_hash != actual_hash:
            completion_error = "state_hash_mismatch"
            _report_runner(
                runner_feedback_ids, completion_error,
                "state_hash в ответе не совпадает с хэшем валидированной work.",
                "Прогони validate_draft и верни его точный state_hash; не описывай будущие действия.",
                raw, {"actual_state_hash": actual_hash, "received_state_hash": candidate_response.state_hash},
            )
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
            _report_runner(
                runner_feedback_ids, completion_error,
                "Валидация или preview финального черновика не прошли.",
                "Почини work и Evidence, прогони validate_draft заново и верни новый state_hash.",
                raw, {"issues": validation_result["issues"], "preview_errors": preview_result["errors"]},
            )
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "Repair the current work and Evidence, run validate_draft again and return the new state_hash.",
                issues=validation_result["issues"],
                preview_errors=preview_result["errors"],
            ))]
            continue
        if case_id is not None:
            # протокол case-form: валидный ответ принимается только когда наблюдение закрыто submit-ом
            open_case = case_service.get_case(case_id)
            if open_case is not None and open_case["status"] == "open":
                # backfill причин unused captures из финального ответа в форму перед проверкой
                if candidate_response.unused_capture_reasons:
                    case_service.fill_form(case_id, unused_capture_reasons=candidate_response.unused_capture_reasons)
                # каждый unused capture должен иметь непустое объяснение
                unused = set((preview_result.get("unused_captures") or {}).keys())
                current_case = case_service.get_case(case_id)
                form = current_case["form"] if current_case is not None else {}
                reasons = form.get("unused_capture_reasons") or {}
                missing = sorted(name for name in unused if not str(reasons.get(name, "")).strip())
                if missing:
                    completion_error = "case_form_incomplete"
                    _report_runner(
                        runner_feedback_ids, completion_error,
                        "Не все unused captures имеют объяснение.",
                        "Заполни set_case(..., unused_capture_reasons={capture: reason}) для каждого unused capture.",
                        raw, {"case_id": case_id, "missing_reasons": missing},
                    )
                    messages = [*messages, HumanMessage(content=completion_recovery(
                        "case_form_incomplete",
                        "Fill set_case(..., unused_capture_reasons={capture: reason}) for every unused capture, then submit.",
                        case_id=case_id,
                        missing_reasons=missing,
                    ))]
                    continue
                completion_error = "case_form_incomplete"
                _report_runner(
                    runner_feedback_ids, completion_error,
                    "Валидный ответ при незакрытом наблюдении: форма не собрана submit-ом.",
                    "Сначала submit(case_id); при пропущенных слотах заполни их set_case и повтори submit.",
                    raw, {"case_id": case_id},
                )
                messages = [*messages, HumanMessage(content=completion_recovery(
                    "case_form_incomplete",
                    "Call submit(case_id) first - it stores the session draft and derives the verdict from facts. "
                    "If it reports missing slots, fill them with set_case and submit again. "
                    "Only then return the final response.",
                    case_id=case_id,
                ))]
                continue
        resolve_recovered(
            runner_feedback_ids,
            "NormalizationResponse прошёл схему, state_hash, валидацию, preview и case-гейт.",
        )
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
        if session.latest_saved_draft_id is not None:
            # submit уже мог сохранить несколько repair-черновиков: результат — explicit latest.
            draft_result = {"ok": True, "draft_id": session.latest_saved_draft_id}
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
            # Safety net не перезаписывает чужой draft и не выдаёт чужой submit за свой успех.
            case = case_service.get_case(case_id)
            result_draft_id = draft_result.get("draft_id")
            if case is not None and case["status"] == "submitted":
                submitted_draft_id = case["form"].get("submitted_result", {}).get("draft_id")
                if submitted_draft_id != result_draft_id:
                    valid = False
                    completion_error = "case_draft_changed"
            if case is not None and case["status"] == "open":
                current_draft_id = case["form"].get("draft_id")
                if current_draft_id not in {initial_case_draft_id, result_draft_id}:
                    valid = False
                    completion_error = "case_draft_changed"
                elif result_draft_id and current_draft_id != result_draft_id:
                    attached = case_service.attach_draft(
                        case_id,
                        result_draft_id,
                        expected_draft_id=initial_case_draft_id,
                        check_draft_unchanged=True,
                    )
                    if not attached.get("ok"):
                        valid = False
                        completion_error = attached.get("error", "case_draft_changed")
                if valid:
                    # Вердикт собирается только из заполненной формы; submit перепроверяет draft под lock.
                    submitted_case = case_service.get_case(case_id)
                    if submitted_case is not None and not case_service.case_status(case_id)["outstanding"]:
                        submitted = case_service.mark_submitted(
                            case_id,
                            case_service.build_result(submitted_case),
                            expected_draft_id=submitted_case["form"].get("draft_id"),
                            check_draft_unchanged=True,
                        )
                        if not submitted.get("ok"):
                            valid = False
                            completion_error = submitted.get("error", "case_already_submitted")
        observation = case_service.get_case(case_id)
    if response_data is not None and response_data.decision == "blocked":
        completion_error = "research_blocked"
    result = {
        "ok": valid,
        "text": text_content(response_data.reason if response_data is not None else content),
        "response": response_data.model_dump(mode="json") if response_data is not None else None,
        "error": None if valid else completion_error,
        "case": observation,
        "budget": {"recursion_limit": recursion_limit, "exceeded": budget_exceeded, "limits": limits},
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
    if trajectory is not None:
        trajectory.record("trace_end", ok=valid, error=result["error"], completion_attempts=completion_attempts)
    return result
