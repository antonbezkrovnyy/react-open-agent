"""Normalization authoring controller with an injected LLM researcher."""

from collections.abc import Callable

from normalization_agent.services import cases as case_service
from normalization_agent.services.runtime import NormalizationRuntimeBase
from normalization_agent.services.workbench import normalization_work
from normalization_agent.storage import research as research_storage


class AuthoringNormalization:
    """Own observation research, durable research records and publication gates."""

    def __init__(self, runtime: NormalizationRuntimeBase) -> None:
        self.runtime = runtime

    @property
    def parser_snapshot(self):
        return self.runtime.parser_snapshot

    @property
    def snapshot(self):
        return self.runtime.snapshot

    def research(
        self,
        evidence_id: str,
        task: str,
        researcher,
        save: bool = False,
        publish: bool = False,
        *,
        case: dict | None = None,
        finalize: Callable[[dict], dict] | None = None,
    ) -> dict:
        # researcher внедряется сверху (entrypoints/agent): services не знает про LLM.
        evidence = self.runtime.evidence(evidence_id)
        if evidence is None:
            return {"ok": False, "error": "normalization_evidence_not_found", "evidence_id": evidence_id}
        if evidence["parser_release"] != self.parser_snapshot.version:
            return {"ok": False, "error": "stale_normalization_evidence", "evidence_id": evidence_id}
        if publish and not save:
            return {"ok": False, "error": "publish_requires_save"}
        # наблюдение заведено до исследования (ритуал парсера): case знает base-релизы прогона
        if case is None:
            case = case_service.start_case(evidence["parser_id"], evidence["raw"], evidence["context"])
        started = research_storage.start_research(evidence, task, self.snapshot.version)
        research_id = started["research_id"]
        work = normalization_work(self.snapshot, evidence["parser_id"])
        if evidence["expected"]:
            # Ingestion/research callers receive the expected golden in their work
            # object; NormalizationSession uses it when constructing a new profile.
            work["expected_evidence"] = {
                "raw": evidence["raw"],
                "context": evidence["context"],
                "expected": evidence["expected"],
                "exact": True,
                "lineage_required": True,
            }
        try:
            result = researcher(
                task,
                evidence["raw"],
                evidence["parser_id"],
                work,
                parser_snapshot=self.parser_snapshot,
                normalization_snapshot=self.snapshot,
                context=evidence["context"],
                allow_save=save,
                allow_publish=publish,
                case_id=case["case_id"],
            )
            if finalize is not None:
                result = finalize(result)
        except Exception as error:
            research_storage.fail_research(research_id, error)
            return {
                "ok": False,
                "research_id": research_id,
                "case_id": case["case_id"],
                "error": f"{type(error).__name__}: {error}",
                "exception_type": type(error).__name__,
            }
        if result.get("ok") and save and not result.get("draft", {}).get("ok"):
            result = {**result, "ok": False, "error": "normalization_draft_not_created"}
        if result.get("ok") and publish and not result.get("publish", {}).get("ok"):
            result = {
                **result,
                "ok": False,
                "error": result.get("publish", {}).get("error", "normalization_release_not_published"),
            }
        research_storage.finish_research(research_id, result)
        if (result.get("case") or {}).get("status") == "submitted":
            # замкнутый ритуал: research цепляется к собранному наблюдению
            case_service.attach_research(case["case_id"], research_id)
        if result.get("publish", {}).get("ok"):
            self.runtime.refresh()
        return {"research_id": research_id, "case_id": case["case_id"], **result}
