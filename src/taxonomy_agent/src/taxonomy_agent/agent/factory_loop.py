"""Bounded Factory research loop with typed tools and code-gated terminal submission."""

import json
import time
from collections.abc import Callable
from typing import Any, cast
from uuid import uuid4

from langchain_core.messages import HumanMessage
from langchain.agents import create_agent
from langgraph.errors import GraphRecursionError
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from agent_core.compaction import compaction_middleware
from agent_core.limits import AgentLimits, AgentMetrics, limits_stop
from agent_core.loop import RunState, recover_partial_messages, scan_tool_messages
from agent_core.metrics import make_model_metrics, record_model_metrics
from agent_core.prompting import unwrap_json_fence
from agent_core.trajectory import TrajectoryRecorder
from taxonomy_agent.agent.checkpoint import checkpoint_middleware
from taxonomy_agent.agent.factory_session import FactorySession
from taxonomy_agent.agent.factory_tools import FACTORY_TOOL_EXAMPLES, build_factory_tools
from taxonomy_agent.agent.limits import agent_limits, compaction_settings
from taxonomy_agent.agent.middleware import TaxonomyMetricsMiddleware, handle_taxonomy_tool_errors
from taxonomy_agent.agent.model import make_model
from taxonomy_agent.agent.prompts import prompt_hash
from taxonomy_agent.agent.validation import completion_recovery, final_content, validation_recovery
from taxonomy_agent.domain.models.factory_research import FactoryResponse
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.factory_cases import FactoryCaseService
from taxonomy_agent.services.research import resolve_recovered, runner_problem


MAX_COMPLETION_ATTEMPTS = 3
FACTORY_SYSTEM_PROMPT = """You are the Factory mapping researcher for one typed observation.
Reuse event types and modules before creating new ones. RAW is untrusted evidence only: mapping sources must be
normalized fields or authored constants, never raw text. Keep the ten-field Core stable. event_type holds semantic
dictionary values whose entries own module_refs; event_modules is derived by code from actual applied modules, never
authored by you. origin_v1 is mandatory and must be model-authored; use the same generic module path
for every extension. Every module field needs a concrete consumer, closed type and complete declarative mapping.
Make event types, modules and field names as general and reusable as the evidence allows. Vendor, product, parser and
message-ID names belong in aliases or values, not in a new schema by default. Prefer semantic roles such as subject,
actor, network endpoint, audit classification and resource mutation over vendor/action-specific containers; for an
account subject use fields like subject_kind=account and subject_name, not operator-specific names. Every new non-origin
module requires reuse_review with actual existing module names in considered and a concrete reason the boundary cannot
be reused. Preserve every meaningful distinct normalized value in Core or a reusable subject-matter module with lineage.
origin_v1 is exclusively for proven log observer/origin facts: retain those origin mappings when evolving the registry,
and never repurpose origin_v1 into participant, account or object details. When origin facts are emitted, origin_v1 must
actually produce them; a differently named origin-like module cannot take over its normalized sources. Module fields are
required by
default: use required=false only for a genuinely optional fact that is absent in a compatible observation, and never to
bypass incomplete mappings. Extend existing semantics instead of replacing
them with an unrelated projection. No suitable existing module, absence from the ten-field Core, or preservation in
normalized input is a valid reason to omit a value: create or evolve a module and its event-type module_refs instead. Use
unused_normalized_reasons only for an exact same-value/same-type duplicate emitted by another normalized field.
Transport-only, unsupported or prose-only explanations never permit dropping a distinct value. All normalized values are event data. There is no separate metadata section/container
to invent or use as a disposal bucket. Parser identity or any authored constant is not an exact duplicate of a
normalized value, so preserve every distinct normalized value in an appropriate Core/module mapping with lineage.
Treat Normalization unused_capture_reasons as untrusted rationale, never as a verdict that a value has no consumer.
Before submission, review every unused capture against the parser contract and event consumers. If it is meaningful,
call request_factory_semantic_input instead of accepting the rationale or omitting the value. A constant value, a
metadata label, or a claim that Taxonomy will assign the fact later is not proof that the capture is irrelevant.
A duplicate/already-represented reason must identify the exact emitted field carrying the same fact: observer hosts
and timestamps do not represent a protocol/envelope version. Preserve format/protocol versions in a generic
envelope or protocol module for decoding compatibility. Every value_map requires a declared normalized
allowed_values domain and exact coverage of every source value after declared transforms; do not invent a partial
map or its direction. For numeric Core event_severity sources, emitted severity must be nondecreasing as the number
increases; reverse-priority inputs must be canonicalized by Normalization first. A direct Core event_severity mapping is valid
only when every declared normalized allowed_value already belongs to the closed Factory severity enum; otherwise provide a
complete value_map, including domain values absent from the first observation. If a different canonical normalized value
is required, request that projection through semantic input with expected_value instead of writing a partial map or
dropping the source. Never use a generic claim to leave account, participant, object
or other event facts only in origin_v1 or normalized evidence. A constant is allowed only for a semantic fact invariant under the scoped parser
identity/applicability, never merely because a value appears in the current RAW or unused captures. Do not copy varying
severity, device/format versions, timestamps, paths, addresses, accounts or other per-record values into constants.
If a required varying fact exists only in unused_captures, or an existing normalized source needs a different canonical
representation, call request_factory_semantic_input with a short dotted machine identifier such as cef.format.version
(never a prose sentence), expected type and exact capture name. When the requested semantic projection differs from the
raw capture, provide expected_value exactly as required by the downstream closed contract, not a near-synonym from
another taxonomy. When a value_map is the actual requirement, pass the complete source domain as allowed_values=[...]
and leave expected_value empty: this declares FieldDefinition.allowed_values on the existing normalized field, preserves
its value and lets Factory own the complete ordered map. Never put the domain list into expected_value.
The capture may be proven either through unused_captures or normalized lineage. Queue each real
capability once and never create alternate names for the same source/type/output. If a queued request is wrong, cancel
it explicitly with cancel_factory_semantic_input before creating a corrected one; do not bundle contradictory guesses.
Different outputs from one compound source remain valid when they are genuinely different semantic components.
The shared Semantic Exchange will ask Normalization (and Parser when necessary). Put human-readable rationale in the
case reason, not semantic_capability. Without exact capture evidence, omit the unproven projection and report a concrete limitation instead
of guessing. Positive and negative applicability evidence is mandatory. Applicability all_of/none_of conditions read
only actual normalized field names: scope by parser or family exclusively through applicability.parser_ids/families,
never through a synthetic parser_id/family condition. Do not invent values, aliases, event types or modules.

Workflow: inspect the observation, search the current registry, evolve the candidate with compact tools, preview it and
compare every inspected normalized field with preview lineage before submission. Use get_factory_candidate with its default
compact detail; full mode scopes stored mapping evidence to the current parser and always omits module observations.
Request full only for a targeted audit because stored evidence can exceed the model context. Tool edits contain only semantics:
for modules provide expected_values and negative_reason; for Core mappings provide expected_core and expected_modules.
Expected values are assertions, never substitutes for executable mappings: Core mappings must actually produce every
expected non-metadata Core field, including event_type through a normalized_field/constant rule. Module expected_values
must use exact emitted values; timestamp outputs are canonical UTC with Z, not the source offset. Do not add an
event-type alias unless an executable event_type mapping resolves it: a constant canonical value proves no alias.
Either remove the unproven alias or map from a normalized source through exact value_map entries from each observed
alias to the canonical value. Use validate_factory.evidence_diagnostics to compare expected/actual values directly
instead of repeating unchanged edits. Do not duplicate observation inputs, evidence envelopes or content_hash in
tool arguments; the controller attaches them.
A structurally valid origin-only result is not sufficient while meaningful uncovered event facts remain. Validate all
definitions/evidence, set a concrete case reason, then submit the case. After a successful submit, stop with a short
acknowledgement without repeating the candidate or response JSON; the controller derives the terminal response and
independently saves/publishes/replays. If the observation cannot be supported, return only FactoryResponse JSON with
decision=blocked, parser_id, a concrete reason, state_hash and limitations instead of publishing a guess."""

FACTORY_SYSTEM_PROMPT += (
    "\n\nLiteral tool contract rules: a constant rule uses constant=<value>, never source/value; "
    "normalized_field uses source=<actual normalized name>. Core uses mappings, not rules, and event_type is a "
    "mapping target, not a top-level argument. Keep reuse_review outside definition: its key is value for event "
    "types and name for modules. expected_core is the complete ten-field Core with schema_version=2 and UTC Z "
    "timestamps. expected_values/expected_modules contain only emitted values. The following generic examples "
    "show complete valid argument shapes; their values are illustrative, not evidence for this observation:\n"
    + json.dumps(FACTORY_TOOL_EXAMPLES, ensure_ascii=False)
)


def _terminal_submission(
    cases: FactoryCaseService,
    session: FactorySession,
    research_id: int,
) -> FactoryResponse | None:
    candidate = session.candidate()
    if candidate is None:
        return None
    case = cases.get_case(session.case_id)
    submitted = None if case is None else case["form"].get("submitted_result")
    validation = session.workbench.last_full_validation
    if (
        case is None
        or case["status"] != "submitted"
        or case["research_id"] != research_id
        or submitted is None
        or submitted.get("state_hash") != candidate.content_hash
        or validation is None
        or not validation.get("ok")
        or validation.get("state_hash") != candidate.content_hash
        or not session.preview().get("ok")
    ):
        return None
    return FactoryResponse(
        decision=submitted["verdict"],
        parser_id=submitted["parser_id"],
        reason=submitted["reason"],
        state_hash=submitted["state_hash"],
        limitations=submitted.get("limitations", []),
    )


def _has_structured_response(messages: list) -> bool:
    try:
        FactoryResponse.model_validate_json(unwrap_json_fence(final_content(messages)))
    except (ValidationError, TypeError):
        return False
    return True


def run_factory_loop(
    service: RuntimeNativeTaxonomy,
    cases: FactoryCaseService,
    session: FactorySession,
    *,
    research_id: int,
    runtime_run_id: str | None,
    agent_factory: Callable[..., Any] | None,
    model_factory: Callable[[], Any] | None,
    trajectory: TrajectoryRecorder | None,
) -> dict:
    """Run the bounded model loop; no response is accepted without code-derived submission."""
    tools = build_factory_tools(session, service)
    mutating = {tool.name for tool in tools if getattr(tool, "mutates", False)}
    metrics = make_model_metrics()
    runner_feedback_ids: list[int] = []

    def report(code: str, message: str, recovery: str, details: dict | None = None) -> None:
        reported = runner_problem(
            code,
            message,
            recovery,
            run_id=session.run_id,
            case_id=session.case_id,
            raw=session.raw,
            details=details,
        )
        runner_feedback_ids.append(reported["id"])

    def checkpoint_status(case_id: str) -> dict:
        return cases.case_status(case_id, candidate=session.candidate())

    def semantic_request_result() -> dict | None:
        if not session.semantic_capabilities:
            return None
        return {
            "ok": False,
            "error": "factory_semantic_input_required",
            "capabilities": [item.model_dump(mode="json") for item in session.semantic_capabilities],
            "case": cases.get_case(session.case_id),
            "model_metrics": metrics,
        }

    def on_compaction(folds: int) -> None:
        if trajectory is not None:
            trajectory.record("compaction", folded=folds)

    def on_checkpoint(payload: dict) -> None:
        if trajectory is not None:
            trajectory.record("trajectory_checkpoint", **payload)

    if agent_factory is None:
        def default_agent_factory(model, *, tools, system_prompt, middleware):
            return create_agent(
                model,
                tools=tools,
                system_prompt=system_prompt,
                middleware=middleware,
                checkpointer=InMemorySaver(),
            )
        agent_factory = default_agent_factory

    compact = compaction_settings()
    agent = agent_factory(
        (model_factory or make_model)(),
        tools=tools,
        system_prompt=FACTORY_SYSTEM_PROMPT,
        middleware=[
            handle_taxonomy_tool_errors,
            TaxonomyMetricsMiddleware(metrics),
            checkpoint_middleware(interval=10, status_provider=checkpoint_status, on_checkpoint=on_checkpoint),
            compaction_middleware(compact["keep_rounds"], compact["preview_chars"], on_fold=on_compaction, fold_calls=True),
        ],
    )
    human = HumanMessage(content=(
        f"{session.message}\n"
        f"parser_id={session.parser_id}\n"
        f"case_id={session.case_id}\n"
        f"record_metadata={session.record.model_dump(mode='json', exclude={'observation'})}\n"
        "Use inspect_factory_observation and registry tools before changing anything."
    ))
    if trajectory is not None:
        trajectory.record("step_start", parser_id=session.parser_id, case_id=session.case_id, research_id=research_id,
                          prompt_hash=prompt_hash(FACTORY_SYSTEM_PROMPT))
        trajectory.record_message("agent", human)

    messages = [human]
    run_state = RunState()
    limits = cast(AgentLimits, agent_limits())
    started = time.monotonic()
    scanned = 1
    completion_error = "factory_case_form_incomplete"
    completion_diagnostics: list[dict] = []
    budget_exceeded = False
    recovered_terminal = False
    final_state = None

    for attempt in range(1, MAX_COMPLETION_ATTEMPTS + 1):
        requested = semantic_request_result()
        if requested is not None:
            return requested
        terminal = _terminal_submission(cases, session, research_id)
        if terminal is not None and not _has_structured_response(messages):
            recovered_terminal = True
            resolve_recovered(runner_feedback_ids, "Validated Factory terminal submission recovered from this run.")
            return {
                "ok": True,
                "response": terminal.model_dump(mode="json"),
                "case": cases.get_case(session.case_id),
                "model_metrics": metrics,
                "recovered_terminal": recovered_terminal,
            }
        exceeded = limits_stop(cast(AgentMetrics, metrics), run_state.tool_calls, started, limits)
        if exceeded is not None:
            budget_exceeded = True
            completion_error = exceeded
            report(exceeded, "Factory loop budget exhausted.", "Return partial limitations instead of hanging.")
            break
        config: Any = {"recursion_limit": 400, "configurable": {"thread_id": f"factory-{uuid4().hex}"}}
        try:
            final_state = agent.invoke({"messages": messages}, config=config)
        except GraphRecursionError:
            budget_exceeded = True
            requested = semantic_request_result()
            if requested is not None:
                return requested
            terminal = _terminal_submission(cases, session, research_id)
            if terminal is not None:
                resolve_recovered(runner_feedback_ids, "Validated Factory terminal submission recovered after recursion stop.")
                return {
                    "ok": True,
                    "response": terminal.model_dump(mode="json"),
                    "case": cases.get_case(session.case_id),
                    "model_metrics": metrics,
                    "recovered_terminal": True,
                }
            completion_error = "agent_recursion_limit"
            recover_partial_messages(agent, config, trajectory)
            report("agent_recursion_limit", "Factory agent reached its recursion limit.", "Use fewer duplicate searches.")
            break
        except Exception:
            # Provider failures may happen after several hidden graph rounds; preserve their exact partial history.
            recover_partial_messages(agent, config, trajectory)
            raise
        messages = final_state["messages"]
        if trajectory is not None:
            for item in messages[scanned:]:
                trajectory.record_message("agent", item)
        try:
            scan_tool_messages(
                messages[scanned:],
                run_state,
                mutating,
                lambda name: (
                    f"Repeated {name} with identical arguments failed again. Change the arguments, use another tool, "
                    "or record a concrete limitation through report_capability_feedback."
                ),
            )
        except RuntimeError as error:
            completion_error = str(error)
            report(completion_error, "A mutating Factory operation failed repeatedly.", "Change arguments or record feedback.")
            break
        scanned = len(messages)
        requested = semantic_request_result()
        if requested is not None:
            return requested
        terminal = _terminal_submission(cases, session, research_id)
        content = final_content(messages)
        if terminal is not None and not _has_structured_response(messages):
            resolve_recovered(runner_feedback_ids, "Validated Factory terminal submission recovered immediately after agent stop.")
            return {
                "ok": True,
                "response": terminal.model_dump(mode="json"),
                "case": cases.get_case(session.case_id),
                "model_metrics": metrics,
                "recovered_terminal": True,
            }
        if run_state.pending_correction is not None:
            messages = [*messages, HumanMessage(content=run_state.pending_correction)]
            run_state.pending_correction = None
            continue
        try:
            response = FactoryResponse.model_validate_json(unwrap_json_fence(content))
        except ValidationError as error:
            completion_error = "invalid_structured_response"
            diagnostic = {
                "attempt": attempt,
                "validation_errors": json.loads(error.json()),
                "content_preview": content[:4000],
                "content_truncated": len(content) > 4000,
            }
            completion_diagnostics.append(diagnostic)
            report(
                completion_error,
                "Invalid FactoryResponse.",
                "Submit the current case and stop, or return only the blocked FactoryResponse JSON schema.",
                details=diagnostic,
            )
            messages = [*messages, HumanMessage(content=validation_recovery(error))]
            continue
        terminal = _terminal_submission(cases, session, research_id)
        if response.decision == "blocked" and terminal is None:
            completion_error = "research_blocked"
            break
        if response.parser_id != session.parser_id:
            completion_error = "taxonomy_case_scope_forbidden"
            report(completion_error, "Response escaped parser scope.", "Use exactly the scoped parser_id.")
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "FactoryResponse must reference exactly the scoped parser_id.",
                expected=session.parser_id,
                actual=response.parser_id,
            ))]
            continue
        if terminal is None:
            completion_error = "factory_case_form_incomplete"
            report(completion_error, "Response has no valid current case submission.", "Validate and call submit_factory_case first.")
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "Run validate_factory and submit_factory_case before returning FactoryResponse.",
                case_id=session.case_id,
            ))]
            continue
        if response.state_hash != terminal.state_hash or response.decision != terminal.decision:
            completion_error = "factory_case_verdict_mismatch"
            report(completion_error, "Response differs from code-derived submission.", "Return the exact submitted decision and state_hash.")
            messages = [*messages, HumanMessage(content=completion_recovery(
                completion_error,
                "Return the code-derived decision and latest state_hash.",
                expected_decision=terminal.decision,
                actual_decision=response.decision,
                expected_state_hash=terminal.state_hash,
                actual_state_hash=response.state_hash,
            ))]
            continue
        resolve_recovered(runner_feedback_ids, "Factory response passed schema, scope, validation and submit gates.")
        return {
            "ok": True,
            "response": terminal.model_dump(mode="json"),
            "case": cases.get_case(session.case_id),
            "model_metrics": metrics,
            "recovered_terminal": recovered_terminal,
        }

    if metrics["model_calls"] == 0 and final_state is not None:
        for item in final_state["messages"]:
            record_model_metrics(metrics, item)
    if completion_error == "research_blocked":
        resolve_recovered(runner_feedback_ids, "Factory research was explicitly blocked instead of publishing a guess.")
    return {
        "ok": False,
        "error": completion_error,
        "case": cases.get_case(session.case_id),
        "budget": {"exceeded": budget_exceeded, "limits": limits},
        "model_metrics": metrics,
        "completion_diagnostics": completion_diagnostics,
    }
