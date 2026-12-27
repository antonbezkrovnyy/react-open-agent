"""Native and MP taxonomy authoring controllers with durable publication gates."""

from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from langchain.agents import create_agent
from langgraph.checkpoint.memory import InMemorySaver
from normalization_agent.domain.models.registry import NormalizationResult

from taxonomy_agent.agent import TAXONOMY_AGENT_RECURSION_LIMIT
from taxonomy_agent.agent.factory_loop import run_factory_loop
from taxonomy_agent.agent.factory_session import FactorySession
from taxonomy_agent.agent.loop import run_suggest
from taxonomy_agent.agent.model import make_model
from taxonomy_agent.agent.modes import TargetMode
from taxonomy_agent.engine.factory import apply_factory
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.factory_cases import FactoryCaseService
from taxonomy_agent.services.research import finish_research, start_research
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy


class AuthoringNativeTaxonomy:
    """Build typed observations and publish only validated model-authored Factory candidates."""

    def __init__(self, factory: RuntimeNativeTaxonomy) -> None:
        self._factory = factory
        self._cases = FactoryCaseService(factory)

    def finalize(self, session: FactorySession, *, allow_save: bool, allow_publish: bool,
                 lease_fence: Callable[[], None] | None = None) -> dict:
        """Apply stale-base, save, publication and replay gates without trusting model output."""
        fence = lease_fence or (lambda: None)
        candidate = session.candidate()
        if candidate is None:
            return {"ok": False, "error": "factory_required_module_missing:origin_v1"}
        validation = session.workbench.last_full_validation
        preview = session.preview()
        if validation is None or not validation.get("ok") or validation.get("state_hash") != candidate.content_hash:
            return {"ok": False, "error": "factory_case_validation_required", "preview": preview}
        if not preview.get("ok"):
            return {"ok": False, "error": "factory_validation_failed", "preview": preview}
        case = self._cases.get_case(session.case_id)
        submitted = None if case is None else case["form"].get("submitted_result")
        if case is None or case["status"] != "submitted" or submitted is None:
            return {"ok": False, "error": "factory_case_form_incomplete"}
        if submitted["state_hash"] != candidate.content_hash:
            return {"ok": False, "error": "factory_case_draft_changed"}
        if submitted["verdict"] == "blocked":
            return {"ok": False, "error": "research_blocked", "case": case}
        if allow_publish and not allow_save:
            return {"ok": False, "error": "publish_requires_save"}

        draft_result = None
        publish_result = None
        if allow_save:
            active = self._factory.load_active()
            base_hash = session.base.content_hash if session.base is not None else ""
            if (active.content_hash if active is not None else "") != base_hash:
                return {"ok": False, "error": "factory_stale_draft", "case": case}
            if active is not None and active.content_hash == candidate.content_hash:
                publish_result = {
                    "ok": True,
                    "status": "unchanged",
                    "version": active.version,
                    "content_hash": active.content_hash,
                }
            elif active is None:
                if not allow_publish:
                    return {"ok": False, "error": "publish_requires_save"}
                fence()
                publish_result = self._factory.publish_genesis(candidate)
                if not publish_result.get("ok"):
                    return {"ok": False, "error": "factory_release_not_published", "publish": publish_result}
            else:
                draft_result = self._factory.save_draft(session.workbench.draft())
                if not draft_result.get("ok"):
                    return {"ok": False, "error": "factory_mapping_not_created", "draft": draft_result}
                attached = self._cases.attach_saved_draft(
                    session.case_id,
                    draft_result["draft_id"],
                    expected_state_hash=candidate.content_hash,
                )
                if not attached.get("ok"):
                    return {"ok": False, "error": attached.get("error", "factory_case_draft_changed")}
                if allow_publish:
                    fence()
                    publish_result = self._factory.publish_draft(draft_result["draft_id"])
                    if not publish_result.get("ok"):
                        return {"ok": False, "error": "factory_release_not_published", "publish": publish_result}

        replay_result = None
        if allow_publish:
            active = self._factory.load_active()
            if active is None:
                return {"ok": False, "error": "factory_active_release_missing"}
            execution = apply_factory(active, session.record)
            replay_result = execution.model_dump(mode="json")
            if not execution.ok:
                return {"ok": False, "error": "factory_replay_failed", "replay": replay_result}

        return {
            "ok": True,
            "case": self._cases.get_case(session.case_id),
            "response": submitted,
            "draft": draft_result,
            "publish": publish_result,
            "replay": replay_result,
            "validation": validation,
            "preview": preview,
            "changes": session.workbench.changes,
        }

    def research_normalized(
        self,
        normalization: NormalizationResult | dict,
        *,
        record_id: UUID,
        tenant_id: UUID | str,
        received_timestamp: datetime,
        raw_reference: str,
        parser_release: int,
        normalization_release: int,
        task: str = "Create or validate the Factory event and reusable modules for this normalized observation.",
        runtime_run_id: str | None = None,
        agent_factory=None,
        model_factory=None,
        trajectory=None,
        allow_save: bool = True,
        allow_publish: bool = True,
        lease_fence: Callable[[], None] | None = None,
    ) -> dict:
        """Start one durable case, run the bounded loop and independently replay its publication."""
        record = self._factory.build_input(
            normalization,
            record_id=record_id,
            tenant_id=tenant_id,
            received_timestamp=received_timestamp,
            raw_reference=raw_reference,
            parser_release=parser_release,
            normalization_release=normalization_release,
        )
        base = self._factory.load_active()
        case = self._cases.start_case(record, base)
        case_id = case["case_id"]
        run_id = uuid4().hex
        research = start_research(
            run_id=run_id,
            case_id=case_id,
            parser_id=record.observation.parser.parser_id,
            base_release=base.version if base is not None else 0,
            parser_release=parser_release,
            normalization_release=normalization_release,
            task=task,
            observation=record.model_dump(mode="json"),
        )
        research_id = research["research_id"]
        self._cases.attach_research(case_id, research_id)
        session = FactorySession(task, record, base, run_id=run_id, case_id=case_id)
        try:
            result = run_factory_loop(
                self._factory,
                self._cases,
                session,
                research_id=research_id,
                runtime_run_id=runtime_run_id,
                agent_factory=agent_factory,
                model_factory=model_factory,
                trajectory=trajectory,
            )
            if result.get("ok"):
                result = self.finalize(
                    session, allow_save=allow_save, allow_publish=allow_publish, lease_fence=lease_fence,
                )
            result.update({
                "run_id": run_id,
                "research_id": research_id,
                "model_metrics": result.get("model_metrics", {}),
            })
        except Exception as error:
            result = {
                "ok": False,
                "error": "tool_execution_failed",
                "message": f"{type(error).__name__}: {error}",
                "exception_type": type(error).__name__,
                "run_id": run_id,
                "research_id": research_id,
                "model_metrics": {},
            }
        result["research"] = finish_research(research_id, result)
        return result


def _make_agent(model, **kwargs):
    """Keep partial graph history available for durable traces after a recursion stop."""
    return create_agent(model, checkpointer=InMemorySaver(), **kwargs)


class AuthoringMpTaxonomy:
    """Run bounded MP mapping research for one RuntimeMpTaxonomy instance."""

    def __init__(self, service: "RuntimeMpTaxonomy") -> None:
        self.service = service

    def research(
        self,
        parser_id: str,
        raw: str,
        task: str = "Create or validate the MP SIEM mapping for this normalized event.",
        *,
        target_mode: TargetMode = "native",
        mp_formula: str | None = None,
        mp_task: str | None = None,
        **kwargs,
    ) -> dict:
        """Run the default LangChain agent while preserving injectable test factories."""
        agent_factory: Callable[..., Any] = kwargs.pop("agent_factory", _make_agent)
        model_factory: Callable[[], Any] = kwargs.pop("model_factory", make_model)
        kwargs.setdefault("recursion_limit", TAXONOMY_AGENT_RECURSION_LIMIT)
        return run_suggest(
            self.service,
            parser_id,
            raw,
            task,
            agent_factory=agent_factory,
            model_factory=model_factory,
            target_mode=target_mode,
            mp_formula=mp_formula,
            mp_task=mp_task,
            **kwargs,
        )
