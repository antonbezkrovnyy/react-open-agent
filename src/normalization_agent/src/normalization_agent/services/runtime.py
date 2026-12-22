from datetime import datetime, timezone

from sqlalchemy import select

from agent_core.dream_trigger import DreamTrigger
from normalization_agent.services import cases as case_service
from normalization_agent.services import parser_registry
from normalization_agent.services import research as research_service
from normalization_agent.storage import dream_artifacts, dream_runs, ingestion, research as research_storage
from normalization_agent.storage.db import as_utc_datetime, ensure_schema
from normalization_agent.storage.releases import load_active
from normalization_agent.storage.requirements import get_requirement, list_requirements
from normalization_agent.storage.db import Session, engine
from normalization_agent.storage.models import NormalizationDraftRecord, NormalizationDreamRunRecord, NormalizationReleaseRecord
from normalization_agent.storage.feedback import list_feedback, report_feedback, resolve_feedback
from normalization_agent.engine.normalize import expand_profile_rules, normalize as normalize_record
from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.services.workbench import normalization_work, publish_work, save_work
from parser_agent.config import Settings
from parser_agent.domain import RegistrySnapshot


def _dream_trigger() -> DreamTrigger:
    max_age = int(Settings.config_value("NORMALIZATION_DREAM_TRIGGER_MAX_AGE_SECONDS") or "86400")
    min_inputs = int(Settings.config_value("NORMALIZATION_DREAM_TRIGGER_MIN_NEW_INPUTS") or "1")
    return DreamTrigger(max_age_seconds=max_age, min_new_inputs=min_inputs)


def _last_applied_dream_run_at() -> datetime | None:
    ensure_schema()
    with Session(engine()) as session:
        record = session.scalar(
            select(NormalizationDreamRunRecord)
            .where(
                NormalizationDreamRunRecord.applied.is_(True),
                NormalizationDreamRunRecord.status == "succeeded",
            )
            .order_by(NormalizationDreamRunRecord.id.desc())
            .limit(1)
        )
    return as_utc_datetime(record.created_at) if record is not None else None


def _dream_input_count() -> int:
    # Входы сна: открытые фидбеки + активные extraction-требования (proxy для
    # объёма работы, накопленной с последнего прогона).
    return len(list_feedback(status="open")) + len(list_requirements(status=""))


def get_dream_run(dream_run_id: str) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        return dream_runs.get_run(session, dream_run_id)


def list_dream_runs(status: str | None = None, limit: int = 50) -> list[dict]:
    ensure_schema()
    with Session(engine()) as session:
        return dream_runs.list_runs(session, status=status, limit=limit)


def get_dream_artifact(dream_run_id: str, kind: str) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        return dream_artifacts.get_artifact(session, dream_run_id, kind)


def list_dream_artifacts(dream_run_id: str) -> list[dict]:
    ensure_schema()
    with Session(engine()) as session:
        return dream_artifacts.list_artifacts(session, dream_run_id)


def get_ingestion(ingestion_id: str) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        return ingestion.get(session, ingestion_id)


def list_ingestion(status: str | None = None, limit: int = 100) -> list[dict]:
    ensure_schema()
    with Session(engine()) as session:
        return ingestion.list_records(session, status=status, limit=limit)


class NormalizationService:
    def __init__(
        self,
        parser_snapshot: RegistrySnapshot | None = None,
        snapshot: NormalizationSnapshot | None = None,
    ):
        self._parser_snapshot = parser_snapshot
        self._snapshot = snapshot
        self._fixed_parser_snapshot = parser_snapshot is not None

    @property
    def parser_snapshot(self) -> RegistrySnapshot:
        if self._parser_snapshot is None:
            self._parser_snapshot = parser_registry.load_active()
        return self._parser_snapshot

    @property
    def snapshot(self) -> NormalizationSnapshot:
        if self._snapshot is None:
            self._snapshot = load_active()
        return self._snapshot

    def refresh(self) -> None:
        if not self._fixed_parser_snapshot:
            self._parser_snapshot = None
        self._snapshot = None

    def status(self) -> dict:
        return {
            "ok": True,
            "release": self.snapshot.version,
            "parser_release": self.parser_snapshot.version,
            "fields": len(self.snapshot.normalization_fields),
            "profiles": len(self.snapshot.normalization_profiles),
            "components": len(self.snapshot.normalization_components),
            "evidence": len(research_storage.list_evidence(limit=100000)),
            "research": research_storage.research_count(),
            "open_feedback": len(list_feedback("open")),
        }

    def ingest(
        self,
        parser_id: str,
        raw: str,
        context: dict | None = None,
        expected: dict | None = None,
    ) -> dict:
        return research_service.capture_evidence(
            self.parser_snapshot,
            parser_id,
            raw,
            context=context,
            expected=expected,
        )

    def evidence(self, evidence_id: str) -> dict | None:
        return research_storage.get_evidence(evidence_id)

    def evidence_list(self, parser_id: str = "", limit: int = 100) -> dict:
        items = research_storage.list_evidence(parser_id, limit)
        return {"ok": True, "items": items, "total": len(items)}

    def search(self, kind: str, query: str = "", mode: str = "hybrid", limit: int = 12) -> dict:
        from normalization_agent.services.semantic import search_entities
        return search_entities(self.snapshot, query, kind, mode, limit)

    def inspect(self, kind: str, entity_id: str) -> dict:
        from normalization_agent.services.semantic import inspect_entity
        return inspect_entity(self.snapshot, kind, entity_id)

    def research_search(self, query: str = "", parser_id: str = "", limit: int = 12) -> dict:
        from normalization_agent.services.semantic import search_research
        return search_research(self.snapshot, query, parser_id, limit)

    def coverage(self) -> dict:
        from normalization_agent.services.batch import normalization_queue
        items = []
        for profile in self.snapshot.normalization_profiles:
            normalized_fields = set()
            unused_captures = set()
            rules, expansion_errors = expand_profile_rules(self.snapshot, profile)
            mapped_fields = {rule.field for rule in rules}
            errors = [{"raw": "", "errors": expansion_errors}] if expansion_errors else []
            for case in profile.evidence:
                result = normalize_record(
                    self.parser_snapshot,
                    self.snapshot,
                    profile.parser_id,
                    case.raw,
                    case.context,
                )
                normalized_fields.update(result.normalized)
                unused_captures.update(result.unused_captures)
                if result.errors:
                    errors.append({"raw": case.raw, "errors": result.errors})
            items.append({
                "parser_id": profile.parser_id,
                "ok": not errors,
                "evidence": len(profile.evidence),
                "normalized_count": len(normalized_fields),
                "normalized_fields": sorted(normalized_fields),
                "mapped_count": len(mapped_fields),
                "mapped_fields": sorted(mapped_fields),
                "unevidenced_fields": sorted(mapped_fields - normalized_fields),
                "unused_captures": sorted(unused_captures),
                "errors": errors,
            })
        queue = normalization_queue(self.parser_snapshot, self.snapshot)
        return {
            "ok": not queue and all(item["ok"] for item in items),
            "release": self.snapshot.version,
            "parser_release": self.parser_snapshot.version,
            "profiles": len(items),
            "covered_profiles": sum(item["ok"] for item in items),
            "required_profiles": len(self.parser_snapshot.parsers),
            "queue": queue,
            "items": items,
        }

    def normalize(
        self,
        parser_id: str,
        raw: str,
        context: dict | None = None,
        *,
        captures: dict | None = None,
        trace: list[dict] | None = None,
    ) -> dict:
        result = normalize_record(
            self.parser_snapshot,
            self.snapshot,
            parser_id,
            raw,
            context,
            captures=captures,
            trace=trace,
        )
        return result.model_dump(mode="json")

    def normalize_evidence(self, evidence_id: str) -> dict:
        evidence = self.evidence(evidence_id)
        if evidence is None:
            return {"ok": False, "error": "normalization_evidence_not_found", "evidence_id": evidence_id}
        result = normalize_record(
            self.parser_snapshot,
            self.snapshot,
            evidence["parser_id"],
            evidence["raw"],
            context=evidence["context"],
            captures=evidence["captures"],
            trace=evidence["parser_trace"],
        )
        return {**result.model_dump(mode="json"), "evidence_id": evidence_id}

    def research(
        self,
        evidence_id: str,
        task: str,
        researcher,
        save: bool = False,
        publish: bool = False,
    ) -> dict:
        # researcher внедряется сверху (entrypoints/agent): services не знает про LLM.
        evidence = self.evidence(evidence_id)
        if evidence is None:
            return {"ok": False, "error": "normalization_evidence_not_found", "evidence_id": evidence_id}
        if evidence["parser_release"] != self.parser_snapshot.version:
            return {"ok": False, "error": "stale_normalization_evidence", "evidence_id": evidence_id}
        if publish and not save:
            return {"ok": False, "error": "publish_requires_save"}
        # наблюдение заведено до исследования (ритуал парсера): case знает base-релизы прогона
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
        except Exception as error:
            research_storage.fail_research(research_id, error)
            return {"ok": False, "research_id": research_id, "case_id": case["case_id"],
                    "error": f"{type(error).__name__}: {error}"}
        if save and not result.get("draft", {}).get("ok"):
            result = {**result, "ok": False, "error": "normalization_draft_not_created"}
        if publish and not result.get("publish", {}).get("ok"):
            result = {**result, "ok": False, "error": result.get("publish", {}).get("error", "normalization_release_not_published")}
        research_storage.finish_research(research_id, result)
        if (result.get("case") or {}).get("status") == "submitted":
            # замкнутый ритуал:research цепляется к собранному наблюдению
            case_service.attach_research(case["case_id"], research_id)
        if result.get("publish", {}).get("ok"):
            self.refresh()
        return {"research_id": research_id, "case_id": case["case_id"], **result}

    def research_list(self, parser_id: str = "", status: str = "", limit: int = 100) -> dict:
        items = research_storage.list_research(parser_id, status, limit)
        return {"ok": True, "items": items, "total": len(items)}

    # --- наблюдение (case-form): имена — зеркало runtime-фасада парсера ---

    def start_case(self, parser_id: str, raw: str, context: dict | None = None) -> dict:
        return case_service.start_case(parser_id, raw, context)

    def get_case(self, case_id: str) -> dict | None:
        return case_service.get_case(case_id)

    def fill_case(self, case_id: str, **slots) -> dict:
        return case_service.fill_form(case_id, **slots)

    def attach_case_draft(self, case_id: str, draft_id: str) -> dict:
        return case_service.attach_draft(case_id, draft_id)

    def case_status(self, case_id: str) -> dict:
        return case_service.case_status(case_id)

    def mark_case_submitted(self, case_id: str, result) -> dict:
        return case_service.mark_submitted(case_id, result)

    def attach_case_research(self, case_id: str, research_id: int) -> dict:
        return case_service.attach_research(case_id, research_id)

    def case_was_submitted(self, case_id: str, result) -> bool:
        return case_service.case_was_submitted(case_id, result)

    def research_detail(self, research_id: int) -> dict | None:
        return research_storage.get_research(research_id)

    def save_draft(self, work: dict) -> dict:
        return save_work(self.parser_snapshot, self.snapshot, work)

    def publish_draft(self, draft_id: str) -> dict:
        result = publish_work(self.parser_snapshot, draft_id)
        if result.get("ok"):
            self.refresh()
        return result

    def drafts(self) -> dict:
        ensure_schema()
        with Session(engine()) as session:
            records = session.scalars(select(NormalizationDraftRecord).order_by(
                NormalizationDraftRecord.updated_at.desc(),
            )).all()
        return {"ok": True, "items": [{
            "draft_id": record.draft_id,
            "base_release": record.base_release,
            "parser_release": record.parser_release,
            "status": record.status,
            "report": record.report,
            "updated_at": record.updated_at,
        } for record in records]}

    def releases(self) -> dict:
        ensure_schema()
        with Session(engine()) as session:
            records = session.scalars(select(NormalizationReleaseRecord).order_by(
                NormalizationReleaseRecord.version.desc(),
            )).all()
        return {"ok": True, "items": [{
            "version": record.version,
            "content_hash": record.content_hash,
            "parser_release": record.parser_release,
            "created_at": record.created_at,
            "active": record.version == self.snapshot.version,
        } for record in records]}

    def requirements(self, status: str = "", parser_id: str = "") -> dict:
        items = list_requirements(status=status, parser_id=parser_id)
        current_release = self.parser_snapshot.version
        items = [{
            **item,
            "current_parser_release": current_release,
            "stale": item["status"] not in {"active", "rejected"} and item["parser_release"] != current_release,
            "stale_active": item["status"] == "active" and item["parser_release"] != current_release,
        } for item in items]
        return {"ok": True, "items": items, "total": len(items), "current_parser_release": current_release}

    def requirement(self, requirement_id: str) -> dict | None:
        stored = get_requirement(requirement_id)
        if stored is None:
            return None
        return {
            "ok": True,
            **stored["requirement"].model_dump(mode="json"),
            "created_at": stored["created_at"],
            "updated_at": stored["updated_at"],
        }

    def requirement_action(self, requirement_id: str, action: str, note: str = "") -> dict:
        from normalization_agent.services import extraction
        handlers = {
            "accept": lambda: extraction.accept_requirement(requirement_id, note),
            "implement": lambda: extraction.implement_requirement(requirement_id, self.parser_snapshot, note),
            "regression_pass": lambda: extraction.regression_pass_requirement(requirement_id, self.parser_snapshot, note),
            "activate": lambda: extraction.activate_requirement(requirement_id, self.parser_snapshot, note),
            "revalidate": lambda: extraction.revalidate_requirement(requirement_id, self.parser_snapshot, note),
            "reject": lambda: extraction.reject_requirement(requirement_id, note),
        }
        handler = handlers.get(action)
        if handler is None:
            return {"ok": False, "error": "unknown_requirement_action"}
        return handler()

    def feedback(self, status: str | None = "open", category: str = "") -> dict:
        items = list_feedback(status, category)
        return {"ok": True, "items": items, "total": len(items)}

    def report_feedback(self, category: str, summary: str, **kwargs) -> dict:
        return report_feedback(category, summary, **kwargs)

    def resolve_feedback(self, feedback_id: int, resolution: str) -> dict:
        return resolve_feedback(feedback_id, resolution)

    def dream_runs(self, limit: int = 100) -> dict:
        items = list_dream_runs(limit=limit)
        return {"ok": True, "items": items, "total": len(items)}

    def get_dream_run(self, dream_run_id: str) -> dict | None:
        return get_dream_run(dream_run_id)

    def list_dream_runs(self, status: str | None = None, limit: int = 50) -> list[dict]:
        return list_dream_runs(status=status, limit=limit)

    def get_dream_artifact(self, dream_run_id: str, kind: str) -> dict | None:
        return get_dream_artifact(dream_run_id, kind)

    def list_dream_artifacts(self, dream_run_id: str) -> list[dict]:
        return list_dream_artifacts(dream_run_id)

    def get_ingestion(self, ingestion_id: str) -> dict | None:
        return get_ingestion(ingestion_id)

    def list_ingestion(self, status: str | None = None, limit: int = 100) -> list[dict]:
        return list_ingestion(status=status, limit=limit)

    def dream(self, apply: bool = False, force_discovery: bool = False, runner=None, force: bool = False) -> dict:
        # runner внедряется сверху (entrypoints -> agent.dream.run_dream): services не знает про LLM-слой.
        if not apply:
            from normalization_agent.services.dream import dream_report
            return dream_report(self.parser_snapshot, self.snapshot)
        if runner is None:
            return {"ok": False, "error": "dream_runner_required"}
        if not force:
            trigger = _dream_trigger()
            last_run_at = _last_applied_dream_run_at()
            inputs_since_last_run = _dream_input_count()
            due = trigger.due(
                last_run_at=last_run_at,
                inputs_since_last_run=inputs_since_last_run,
                now=datetime.now(timezone.utc),
            )
            if not due["due"]:
                return {
                    "ok": True,
                    "due": False,
                    "reason": due["reason"],
                    "age_seconds": due["age_seconds"],
                    "inputs_since_last_run": inputs_since_last_run,
                    "trigger": {"max_age_seconds": trigger.max_age_seconds, "min_new_inputs": trigger.min_new_inputs},
                    "message": "Dream ещё не созрел: ни порога возраста, ни порога объёма входа не достигнут.",
                }
        previous = self.snapshot.version
        result = runner(self.parser_snapshot, self.snapshot, apply=True, force_discovery=force_discovery)
        published_version = result.get("application", {}).get("publication", {}).get("version", previous)
        if published_version != previous:
            self.refresh()
        return result
