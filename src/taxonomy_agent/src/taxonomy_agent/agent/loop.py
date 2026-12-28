"""Bounded LLM taxonomy loop with full traces, submit gate and controller persistence."""

import time
from collections.abc import Callable
from typing import Any, cast
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.errors import GraphRecursionError
from pydantic import ValidationError

from agent_core.compaction import compaction_middleware
from agent_core.limits import AgentLimits, AgentMetrics, limits_stop
from agent_core.loop import RunState, recover_partial_messages, scan_tool_messages
from agent_core.metrics import make_model_metrics, record_model_metrics
from agent_core.trajectory import TrajectoryRecorder
from taxonomy_agent.agent.checkpoint import checkpoint_middleware
from taxonomy_agent.agent.limits import agent_limits, compaction_settings
from taxonomy_agent.agent.middleware import TaxonomyMetricsMiddleware, handle_taxonomy_tool_errors
from taxonomy_agent.agent.modes import TargetMode, validate_mp_arguments
from taxonomy_agent.agent.model import make_model
from taxonomy_agent.agent.prompts import observation_prompt, prompt_hash, system_prompt as build_system_prompt
from taxonomy_agent.agent.session import TaxonomySession
from taxonomy_agent.agent.tools import build_tools
from taxonomy_agent.agent.validation import completion_recovery, final_content, parse_response, validation_recovery
from taxonomy_agent.domain.models.mapping import TaxonomyObservation
from taxonomy_agent.domain.models.response import TaxonomyResponse
from taxonomy_agent.services.cases import TaxonomyCaseService
from taxonomy_agent.services.research import finish_research, resolve_recovered, runner_problem, start_research
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy


MAX_COMPLETION_ATTEMPTS = 3


def _execute(
    service: "RuntimeMpTaxonomy",
    session: TaxonomySession,
    inspection: dict,
    *,
    task: str,
    raw: str,
    context: dict | None,
    case_id: str | None,
    run_id: str,
    research_id: int,
    runtime_run_id: str | None,
    agent_factory: Callable[..., Any],
    model_factory: Callable[[], Any],
    metrics_factory: Callable[[], dict],
    recursion_limit: int,
    checkpoint_interval: int,
    system_prompt: str | None,
    trajectory: TrajectoryRecorder | None,
    allow_save: bool,
    allow_publish: bool,
    target_mode: TargetMode,
    mp_formula: str | None,
    mp_task: str | None,
) -> dict:
    parser_id = session.parser_id
    case_service = TaxonomyCaseService(service, target_mode=target_mode)
    tools = build_tools(session, service, include_case_tools=case_id is not None, target_mode=target_mode)
    mutating_tools = {tool.name for tool in tools if getattr(tool, "mutates", False)}
    metrics = metrics_factory()
    runner_feedback_ids: list[int] = []
    inspection["runner_feedback_ids"] = runner_feedback_ids
    inspection["research_id"] = research_id

    def report(code: str, message: str, recovery: str, details: dict | None = None) -> None:
        reported = runner_problem(
            code,
            message,
            recovery,
            run_id=run_id,
            case_id=case_id,
            raw=raw,
            details=details,
        )
        runner_feedback_ids.append(reported["id"])

    def on_compaction(folds: int) -> None:
        if trajectory is not None:
            trajectory.record("compaction", folded=folds)

    def on_checkpoint(payload: dict) -> None:
        if trajectory is not None:
            trajectory.record("trajectory_checkpoint", **payload)

    def checkpoint_status(observed_case_id: str) -> dict:
        candidate = session.candidate()
        validation = session.workbench.last_full_validation
        if validation is None or validation.get("state_hash") != candidate.content_hash:
            validation = {"ok": False, "state_hash": candidate.content_hash, "issues": ["taxonomy_case_validation_required"]}
        return case_service.case_status(
            observed_case_id,
            candidate=candidate,
            observation=session.observation,
            validation=validation,
        )

    def terminal_submission() -> TaxonomyResponse | None:
        """Recover only a fully validated submit from this exact run after a graph stop."""
        if case_id is None:
            return None
        submitted_case = case_service.get_case(case_id)
        submitted_result = None if submitted_case is None else submitted_case["form"].get("submitted_result")
        candidate = session.candidate()
        validation = session.workbench.last_full_validation
        if (
            submitted_case is None
            or submitted_case["status"] != "submitted"
            or submitted_case["research_id"] != research_id
            or submitted_result is None
            or submitted_result.get("state_hash") != candidate.content_hash
            or validation is None
            or not validation.get("ok")
            or validation.get("state_hash") != candidate.content_hash
            or not session.preview().get("ok")
        ):
            return None
        return TaxonomyResponse(
            decision=submitted_result["verdict"],
            parser_id=parser_id,
            reason=submitted_result["reason"],
            state_hash=submitted_result["state_hash"],
            limitations=submitted_result.get("limitations", []),
            unused_normalized_reasons=submitted_result.get("unused_normalized_reasons", {}),
        )

    selected_prompt = system_prompt if system_prompt is not None else build_system_prompt(service.taxonomy, target_mode)
    compact = compaction_settings()
    agent = agent_factory(
        model_factory(),
        tools=tools,
        system_prompt=selected_prompt,
        middleware=[
            handle_taxonomy_tool_errors,
            TaxonomyMetricsMiddleware(metrics),
            checkpoint_middleware(
                interval=checkpoint_interval,
                status_provider=checkpoint_status if case_id is not None else None,
                on_checkpoint=on_checkpoint,
            ),
            compaction_middleware(
                compact["keep_rounds"], compact["preview_chars"], on_fold=on_compaction, fold_calls=True,
            ),
        ],
    )
    messages = [HumanMessage(content=observation_prompt(
        task,
        raw,
        parser_id,
        context=context,
        case_id=case_id,
        available_mapping=any(item.parser_id == parser_id for item in session.base.mappings),
        target_mode=target_mode,
        mp_formula=mp_formula,
        mp_task=mp_task,
    ))]
    if trajectory is not None:
        trajectory.record("step_start", parser_id=parser_id, case_id=case_id, research_id=research_id, prompt_hash=prompt_hash(selected_prompt))
        trajectory.record_message("agent", messages[0])

    response_data: TaxonomyResponse | None = None
    content = ""
    completion_error: str | None = None
    budget_exceeded = False
    completion_attempts = 0
    final_state = None
    run_state = RunState()
    recovered_terminal_submission = False
    scanned = len(messages)
    limits = cast(AgentLimits, agent_limits())
    started = time.monotonic()

    for attempt in range(1, MAX_COMPLETION_ATTEMPTS + 1):
        completion_attempts = attempt
        response_data = terminal_submission()
        if response_data is not None:
            recovered_terminal_submission = True
            completion_error = None
            resolve_recovered(runner_feedback_ids, "Validated terminal submit recovered from the current run.")
            break
        exceeded = limits_stop(cast(AgentMetrics, metrics), run_state.tool_calls, started, limits)
        if exceeded is not None:
            budget_exceeded = True
            completion_error = exceeded
            report(exceeded, "Taxonomy loop budget exhausted.", "Return partial limitations instead of hanging.")
            break
        config: dict = {"recursion_limit": recursion_limit}
        if getattr(agent, "checkpointer", None) is not None:
            config["configurable"] = {"thread_id": f"taxonomy-{uuid4().hex}"}
        try:
            final_state = agent.invoke({"messages": messages}, config=config)
        except GraphRecursionError:
            budget_exceeded = True
            response_data = terminal_submission()
            if response_data is not None:
                recovered_terminal_submission = True
                completion_error = None
                resolve_recovered(runner_feedback_ids, "Validated terminal submit recovered after graph recursion stop.")
                if trajectory is not None:
                    trajectory.record("terminal_submit_recovered", recursion_limit=recursion_limit)
                break
            completion_error = "agent_recursion_limit"
            recovered = recover_partial_messages(agent, config, trajectory)
            if trajectory is not None:
                trajectory.record("recursion_stop", recursion_limit=recursion_limit, recovered_messages=recovered)
            report("agent_recursion_limit", "Taxonomy agent reached its recursion limit.", "Use fewer duplicate searches and one complete upsert.")
            break
        messages = final_state["messages"]
        if trajectory is not None:
            for item in messages[scanned:]:
                trajectory.record_message("agent", item)
        try:
            scan_tool_messages(
                messages[scanned:],
                run_state,
                mutating_tools,
                lambda name: (
                    f"Repeated {name} with identical arguments failed again. Change the arguments, use another tool, "
                    "or record a concrete limitation through report_capability_feedback."
                ),
            )
        except RuntimeError as error:
            completion_error = str(error)
            report(completion_error, "A mutating taxonomy operation failed repeatedly.", "Change arguments or record feedback.")
            break
        scanned = len(messages)
        response_data = terminal_submission()
        if response_data is not None:
            completion_error = None
            resolve_recovered(runner_feedback_ids, "Validated terminal submit accepted without another model call.")
            break
        exceeded = limits_stop(cast(AgentMetrics, metrics), run_state.tool_calls, started, limits)
        if exceeded is not None:
            budget_exceeded = True
            response_data = terminal_submission()
            if response_data is not None:
                recovered_terminal_submission = True
                completion_error = None
                resolve_recovered(runner_feedback_ids, "Validated terminal submit recovered at the tool budget boundary.")
                break
            completion_error = exceeded
            report(exceeded, "Taxonomy loop budget exhausted during tool execution.", "Preserve partial research and limitations.")
            break
        if run_state.pending_correction is not None:
            messages = [*messages, HumanMessage(content=run_state.pending_correction)]
            run_state.pending_correction = None
            continue
        content = final_content(messages)
        try:
            candidate_response = parse_response(content)
        except ValidationError as error:
            completion_error = "invalid_structured_response"
            report(completion_error, "Invalid TaxonomyResponse.", "Return only the response JSON schema.", {"validation_errors": str(error)})
            messages = [*messages, HumanMessage(content=validation_recovery(error))]
            continue
        if candidate_response.parser_id != parser_id:
            completion_error = "taxonomy_case_scope_forbidden"
            report(completion_error, "Response escaped parser scope.", "Use exactly the scoped parser_id.")
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "TaxonomyResponse must reference exactly the scoped parser_id.",
                expected=parser_id,
                actual=candidate_response.parser_id,
            ))]
            continue
        if candidate_response.decision == "blocked":
            response_data = candidate_response
            break
        candidate = session.candidate()
        latest_validation = session.workbench.last_full_validation
        if (
            candidate_response.state_hash != candidate.content_hash
            or latest_validation is None
            or latest_validation.get("state_hash") != candidate.content_hash
            or not latest_validation.get("ok")
        ):
            completion_error = "state_hash_mismatch"
            report(completion_error, "Response lacks the latest successful validation hash.", "Validate current work and copy its exact state_hash.")
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "Run validate_draft on the current candidate and return its exact successful state_hash.",
                actual_state_hash=candidate.content_hash,
                received_state_hash=candidate_response.state_hash,
            ))]
            continue
        validation_result = session.validate()
        preview_result = session.preview()
        if not validation_result["ok"] or not preview_result["ok"]:
            completion_error = "taxonomy_validation_failed"
            report(completion_error, "Final candidate failed validation or preview.", "Repair all issues and validate again.", {
                "issues": validation_result["issues"], "preview_errors": preview_result.get("errors", []),
            })
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "Repair the candidate, preview it, run validate_draft again and return the new state_hash.",
                issues=validation_result["issues"],
                preview_errors=preview_result.get("errors", []),
            ))]
            continue
        if case_id is not None:
            submitted_case = case_service.get_case(case_id)
            submitted_result = None if submitted_case is None else submitted_case["form"].get("submitted_result")
            if (
                submitted_case is None
                or submitted_case["status"] != "submitted"
                or submitted_result is None
                or submitted_result.get("state_hash") != candidate.content_hash
                or submitted_case["research_id"] != research_id
            ):
                completion_error = "taxonomy_case_form_incomplete"
                report(completion_error, "Accepted response has no winning case submission.", "Call set_case and submit before the final response.")
                messages = [*messages, HumanMessage(content=completion_recovery(
                    completion_error,
                    "Call submit(case_id) after set_case. Only this run's submitted result and state_hash can be accepted.",
                    case_id=case_id,
                ))]
                continue
            derived = submitted_result["verdict"]
        else:
            base = session.base
            had_mapping = any(item.parser_id == parser_id for item in base.mappings)
            derived = "reuse" if candidate.content_hash == base.content_hash else ("extend" if had_mapping else "new_mapping")
        if candidate_response.decision != derived:
            completion_error = "taxonomy_case_verdict_mismatch"
            report(completion_error, "Response decision differs from code derivation.", "Return the code-derived decision.")
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "Return the code-derived decision; do not choose a verdict by preference.",
                expected=derived,
                actual=candidate_response.decision,
            ))]
            continue
        resolve_recovered(runner_feedback_ids, "Taxonomy response passed schema, validation, preview, state hash and submit gates.")
        response_data = candidate_response
        break

    if trajectory is not None and final_state is not None:
        for item in final_state.get("messages", []):
            if isinstance(item, AIMessage):
                trajectory.record_message("agent", item)
    if metrics["model_calls"] == 0 and final_state is not None:
        for item in final_state["messages"]:
            if isinstance(item, AIMessage):
                record_model_metrics(metrics, item)
    validation_result = session.workbench.last_full_validation or {
        "ok": False,
        "state_hash": session.candidate().content_hash,
        "issues": ["taxonomy_case_validation_required"],
    }
    preview_result = session.preview()
    accepted = response_data is not None and response_data.decision != "blocked"
    valid = accepted and (not budget_exceeded or recovered_terminal_submission) and validation_result["ok"] and preview_result["ok"]
    if allow_publish and not allow_save:
        valid = False
        completion_error = "publish_requires_save"

    draft_result = None
    publish_result = None
    mp_artifact = None
    mp_artifact_report = None
    candidate = session.candidate()
    active = service.load_active()
    active_mp_artifact = None
    if target_mode == "mp":
        from taxonomy_agent.services.mp.artifacts import (
            get_mp_artifact_for_release,
            prepare_mp_artifact,
            store_unchanged_mp_artifact,
        )
    if valid and allow_publish and target_mode == "mp" and candidate.content_hash == active.content_hash:
        active_mp_artifact = get_mp_artifact_for_release(parser_id, active.version)
    if valid and allow_publish and target_mode == "mp":
        submitted_case = case_service.get_case(case_id) if case_id is not None else None
        formula = (
            active_mp_artifact.formula.decode("utf-8")
            if active_mp_artifact is not None
            else None if submitted_case is None else submitted_case["form"].get("mp_formula")
        )
        if not formula:
            if target_mode == "mp":
                valid = False
                completion_error = "taxonomy_case_form_incomplete"
        else:
            parser = next(
                (
                    item
                    for item in service.normalization_service.parser_snapshot.parsers
                    if item.parser_id == parser_id
                ),
                None,
            )
            mp_artifact_report = prepare_mp_artifact(
                session.observation,
                negative_evidence=[] if parser is None else list(parser.negative_evidence),
                case_id=case_id or "",
                research_id=research_id,
                runtime_run_id=runtime_run_id,
                taxonomy=service.taxonomy,
                formula=formula,
                expected_event=preview_result["event"],
                parser_observation=(
                    getattr(parser, "observation", None)
                    if parser is not None and getattr(parser, "raw", None) == session.observation.raw_evidence
                    else None
                ),
            )
            if not mp_artifact_report.get("ok"):
                valid = False
                completion_error = mp_artifact_report.get("error", "taxonomy_mp_validation_failed")
            else:
                mp_artifact = active_mp_artifact or mp_artifact_report["artifact"]
    if valid and allow_save:
        if active.content_hash != session.base.content_hash:
            valid = False
            completion_error = "stale_taxonomy_draft"
            draft_result = {"ok": False, "error": "stale_taxonomy_draft"}
        elif service.normalization_service.snapshot.version != session.observation.parser.normalization_release:
            valid = False
            completion_error = "stale_normalization_release"
            draft_result = {"ok": False, "error": "stale_normalization_release"}
        elif candidate.content_hash == active.content_hash:
            draft_result = {"ok": True, "draft_id": None}
        else:
            draft_result = service.save_draft(
                candidate,
                normalization_release=session.observation.parser.normalization_release,
                base_release=active.version,
            )
        if not draft_result.get("ok"):
            valid = False
            if completion_error not in {"stale_taxonomy_draft", "stale_normalization_release"}:
                completion_error = "taxonomy_mapping_not_created"
        elif case_id is not None and draft_result.get("draft_id"):
            attached = case_service.attach_saved_draft(
                case_id,
                draft_result["draft_id"],
                expected_state_hash=candidate.content_hash,
            )
            if not attached.get("ok"):
                valid = False
                completion_error = attached.get("error", "taxonomy_case_draft_changed")
        if valid and allow_publish and draft_result.get("draft_id"):
            if mp_artifact is None:
                publish_result = service.publish_draft(draft_result["draft_id"])
            else:
                publish_result = service.publish_draft(draft_result["draft_id"], mp_artifact=mp_artifact)
            if not publish_result.get("ok"):
                valid = False
                completion_error = "taxonomy_release_not_published"
        elif valid and allow_publish and active_mp_artifact is not None:
            publish_result = {
                "ok": True,
                "status": "unchanged",
                "version": active.version,
                "mp_artifact": active_mp_artifact.public_dict(),
            }
        elif valid and allow_publish and mp_artifact is not None:
            try:
                publish_result = {
                    "ok": True,
                    "status": "unchanged",
                    "version": active.version,
                    "mp_artifact": store_unchanged_mp_artifact(mp_artifact, taxonomy_release=active.version),
                }
            except ValueError as error:
                valid = False
                completion_error = str(error)
        if valid and allow_publish and mp_artifact is not None and not (
            publish_result and publish_result.get("mp_artifact")
        ):
            valid = False
            completion_error = "taxonomy_mp_artifact_mismatch"
    if response_data is not None and response_data.decision == "blocked":
        valid = False
        completion_error = "research_blocked"
    observation_case = case_service.get_case(case_id) if case_id is not None else None
    response_payload = response_data.model_dump(mode="json") if response_data is not None else None
    if response_payload is not None and response_data is not None and response_data.decision != "blocked":
        submitted_result = (observation_case or {}).get("form", {}).get("submitted_result", {})
        definition = next((item for item in candidate.mappings if item.parser_id == parser_id), None)
        response_payload["unused_normalized_reasons"] = submitted_result.get("unused_normalized_reasons") or (
            {} if definition is None else definition.unused_normalized_reasons
        )
    result = {
        "ok": valid,
        "text": response_data.reason if response_data is not None else content,
        "response": response_payload,
        "error": None if valid else completion_error or "invalid_structured_response",
        "case": observation_case,
        "run_id": run_id,
        "research_id": research_id,
        "budget": {"recursion_limit": recursion_limit, "exceeded": budget_exceeded, "limits": limits},
        "completion_attempts": completion_attempts,
        "preview": preview_result,
        "validation": validation_result,
        "changes": session.workbench.changes,
        "model_metrics": metrics,
    }
    if session.workbench.changes:
        result["work"] = session.workbench.work
    if draft_result is not None:
        result["draft"] = draft_result
    if publish_result is not None:
        result["publish"] = publish_result
    if mp_artifact_report is not None:
        result["mp_validation"] = {key: value for key, value in mp_artifact_report.items() if key != "artifact"}
    if publish_result is not None and publish_result.get("mp_artifact") is not None:
        result["mp_artifact"] = publish_result["mp_artifact"]
    if trajectory is not None:
        trajectory.record("trace_end", ok=valid, error=result["error"], completion_attempts=completion_attempts)
    return result


def run_suggest(
    service: "RuntimeMpTaxonomy",
    parser_id: str,
    raw: str,
    task: str = "Create or validate the MP SIEM mapping for this normalized event.",
    *,
    context: dict | None = None,
    case_id: str | None = None,
    create_case: bool = False,
    allow_save: bool = False,
    allow_publish: bool = False,
    agent_factory: Callable[..., Any],
    model_factory: Callable[[], Any] = make_model,
    metrics_factory: Callable[[], dict] = make_model_metrics,
    recursion_limit: int = 100,
    checkpoint_interval: int = 10,
    system_prompt: str | None = None,
    trajectory: TrajectoryRecorder | None = None,
    target_mode: TargetMode = "native",
    mp_formula: str | None = None,
    mp_task: str | None = None,
    runtime_run_id: str | None = None,
) -> dict:
    """Run one durable investigation; only this controller saves or publishes valid work."""
    validate_mp_arguments(target_mode, mp_formula=mp_formula, mp_task=mp_task)
    if mp_formula is not None and not create_case and case_id is None:
        return {"ok": False, "error": "invalid_tool_arguments", "message": "mp_formula requires a case."}
    if create_case and case_id is not None:
        return {"ok": False, "error": "invalid_tool_arguments", "message": "Use case_id or create_case, not both."}
    if create_case:
        case_id = service.start_case(parser_id, raw, context)["case_id"]
    active = service.load_active()
    base = active
    if case_id is not None:
        case = service.get_case(case_id)
        if case is None:
            return {"ok": False, "error": "taxonomy_case_not_found", "case_id": case_id}
        if case["parser_id"] != parser_id:
            return {"ok": False, "error": "taxonomy_case_scope_forbidden", "case_id": case_id}
        if case["status"] != "open":
            return {"ok": False, "error": "taxonomy_case_already_submitted" if case["status"] == "submitted" else "taxonomy_case_stale"}
        if (
            case["base_release"] != active.version
            or case["parser_release"] != service.normalization_service.parser_snapshot.version
            or case["normalization_release"] != service.normalization_service.snapshot.version
        ):
            return {"ok": False, "error": "taxonomy_case_stale", "case_id": case_id}
        loaded_base = service.load_release(case["base_release"])
        if loaded_base is not None:
            base = loaded_base
    if mp_formula is not None:
        assert case_id is not None
        attached = TaxonomyCaseService(service, target_mode=target_mode).fill_form(
            case_id,
            parser_id=parser_id,
            mp_formula=mp_formula,
        )
        if not attached.get("ok"):
            return attached
    inspection = service.inspect_normalization(parser_id, raw, context)
    run_id = uuid4().hex
    research = start_research(
        run_id=run_id,
        case_id=case_id,
        parser_id=parser_id,
        base_release=base.version,
        parser_release=service.normalization_service.parser_snapshot.version,
        normalization_release=service.normalization_service.snapshot.version,
        task=task,
        observation=inspection,
    )
    research_id = research["research_id"]
    if case_id is not None:
        TaxonomyCaseService(service, target_mode=target_mode).attach_research(case_id, research_id)
    if trajectory is not None:
        trajectory.record("research_start", run_id=run_id, research_id=research_id, case_id=case_id)
    try:
        if not inspection.get("ok") or inspection.get("observation") is None:
            result = {
                "ok": False,
                "error": "taxonomy_observation_failed",
                "response": None,
                "case": service.get_case(case_id) if case_id is not None else None,
                "run_id": run_id,
                "research_id": research_id,
                "inspection": inspection,
                "model_metrics": make_model_metrics(),
            }
        else:
            observation = TaxonomyObservation.model_validate(inspection["observation"])
            session = TaxonomySession(
                task,
                raw,
                observation,
                base,
                run_id=run_id,
                case_id=case_id,
                inspection=inspection,
            )
            result = _execute(
                service,
                session,
                inspection,
                task=task,
                raw=raw,
                context=context,
                case_id=case_id,
                run_id=run_id,
                research_id=research_id,
                runtime_run_id=runtime_run_id,
                agent_factory=agent_factory,
                model_factory=model_factory,
                metrics_factory=metrics_factory,
                recursion_limit=recursion_limit,
                checkpoint_interval=checkpoint_interval,
                system_prompt=system_prompt,
                trajectory=trajectory,
                allow_save=allow_save,
                allow_publish=allow_publish,
                target_mode=target_mode,
                mp_formula=mp_formula,
                mp_task=mp_task,
            )
    except Exception as error:
        if trajectory is not None:
            trajectory.record("runner_exception", exception_type=type(error).__name__, message=str(error))
        result = {
            "ok": False,
            "error": "tool_execution_failed",
            "message": f"{type(error).__name__}: {error}",
            "exception_type": type(error).__name__,
            "run_id": run_id,
            "research_id": research_id,
            "model_metrics": make_model_metrics(),
        }
    result["research"] = finish_research(research_id, result)
    if trajectory is not None:
        trajectory.record("research_finish", research_id=research_id, ok=result["ok"])
    return result
