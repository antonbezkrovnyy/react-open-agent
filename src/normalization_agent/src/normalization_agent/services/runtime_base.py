"""Shared normalization runtime machinery: neutral base for Native and MP runtimes.

This module is mode-neutral by construction. The two mode seams are explicit:

- ``formula_executor`` — the executor for profile compositions. Native leaves it
  ``None`` (an MP profile in a Native process fails closed with
  ``mp_formula_executor_required``); MP binds the official SDK executor.
- ``_case_service()`` — the case-flow module. Native returns ``services.cases``;
  MP returns ``services.mp.cases`` (profile resolution from the process env and
  official replay before every verdict/result derivation).

Storage access, snapshot loading, search, drafts, releases, requirements and
feedback live here once; neither runtime duplicates them.
"""

from typing import cast

from sqlalchemy import select

from normalization_agent.domain.mp.parser import MpParserSnapshot
from normalization_agent.engine.parser_contract import snapshot_kwargs
from normalization_agent.services import parser_registry
from normalization_agent.services import research as research_service
from normalization_agent.services import transformations as requirement_service
from normalization_agent.storage import dream_artifacts, dream_runs, ingestion, research as research_storage
from normalization_agent.storage.db import ensure_schema
from normalization_agent.storage.releases import load_active
from normalization_agent.storage.db import Session, engine
from normalization_agent.storage.models import NormalizationDraftRecord, NormalizationReleaseRecord
from normalization_agent.storage.feedback import list_feedback, report_feedback, resolve_feedback
from normalization_agent.engine.normalize import expand_profile_rules, normalize as normalize_record
from normalization_agent.domain.models.registry import NormalizationSnapshot
from parser_agent.domain import RegistrySnapshot


def _workbench_service():
    from normalization_agent.services import workbench

    return workbench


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


class NormalizationRuntimeBase:
    """Mode-neutral runtime surface shared by Native and MP normalization."""

    formula_executor = None

    def __init__(
        self,
        parser_snapshot: RegistrySnapshot | MpParserSnapshot | None = None,
        snapshot: NormalizationSnapshot | None = None,
        formula_executor=None,
    ):
        self._parser_snapshot = parser_snapshot
        self._snapshot = snapshot
        self._fixed_parser_snapshot = parser_snapshot is not None
        if formula_executor is not None:
            # Transient mode binding for proofs built on top of this runtime
            # (e.g. capability proof in a session); the class default stays mode-neutral.
            self.formula_executor = formula_executor

    @property
    def parser_snapshot(self) -> RegistrySnapshot:
        if self._parser_snapshot is None:
            self._parser_snapshot = parser_registry.load_active()
        return cast(RegistrySnapshot, self._parser_snapshot)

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
                    formula_executor=self.formula_executor,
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
            formula_executor=self.formula_executor,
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
            formula_executor=self.formula_executor,
        )
        return {**result.model_dump(mode="json"), "evidence_id": evidence_id}

    def research_list(self, parser_id: str = "", status: str = "", limit: int = 100) -> dict:
        items = research_storage.list_research(parser_id, status, limit)
        return {"ok": True, "items": items, "total": len(items)}

    # --- наблюдение (case-form): имена — зеркало runtime-фасада парсера ---

    def _case_service(self):
        """Mode seam: bind the mode-specific case-flow module in the runtime subclass."""
        raise NotImplementedError("normalization_case_service_not_bound")

    def start_case(self, parser_id: str, raw: str, context: dict | None = None) -> dict:
        return self._case_service().start_case(parser_id, raw, context)

    def get_case(self, case_id: str) -> dict | None:
        return self._case_service().get_case(case_id)

    def fill_case(self, case_id: str, **slots) -> dict:
        return self._case_service().fill_form(case_id, **slots)

    def attach_case_draft(self, case_id: str, draft_id: str) -> dict:
        return self._case_service().attach_draft(case_id, draft_id)

    def case_status(self, case_id: str) -> dict:
        return self._case_service().case_status(case_id, **snapshot_kwargs(self.parser_snapshot))

    def mark_case_submitted(self, case_id: str, result) -> dict:
        return self._case_service().mark_submitted(case_id, result)

    def attach_case_research(self, case_id: str, research_id: int) -> dict:
        return self._case_service().attach_research(case_id, research_id)

    def case_was_submitted(self, case_id: str, result) -> bool:
        return self._case_service().case_was_submitted(case_id, result)

    def research_detail(self, research_id: int) -> dict | None:
        return research_storage.get_research(research_id)

    def save_draft(self, work: dict) -> dict:
        return _workbench_service().save_work(self.parser_snapshot, self.snapshot, work, formula_executor=self.formula_executor)

    def get_draft(self, draft_id: str) -> dict | None:
        from normalization_agent.storage.drafts import get_draft
        return get_draft(draft_id)

    def publish_draft(self, draft_id: str) -> dict:
        result = _workbench_service().publish_work(self.parser_snapshot, draft_id, formula_executor=self.formula_executor)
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

    def requirements(self, status: str = "", parser_id: str = "", limit: int = 100) -> dict:
        items = requirement_service.list_requirements(
            status=status or None,
            parser_id=parser_id or None,
            limit=limit,
        )
        current_release = self.parser_snapshot.version
        items = [{
            **item,
            "current_parser_release": current_release,
            "stale": (
                item["parser_release"] if item["status"] == "succeeded" else item["base_parser_release"]
            ) != current_release,
        } for item in items]
        return {"ok": True, "items": items, "total": len(items), "current_parser_release": current_release}

    def requirement(self, requirement_id: str) -> dict | None:
        stored = requirement_service.get_requirement(requirement_id)
        return None if stored is None else {"ok": True, **stored}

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

    def dream(self, apply: bool = False, force_discovery: bool = False, runner=None) -> dict:
        # runner внедряется сверху (entrypoints -> agent.dream.run_dream): services не знает про LLM-слой.
        if not apply:
            from normalization_agent.services.dream import dream_report
            return dream_report(self.parser_snapshot, self.snapshot, formula_executor=self.formula_executor)
        if runner is None:
            return {"ok": False, "error": "dream_runner_required"}
        previous = self.snapshot.version
        result = runner(
            self.parser_snapshot,
            self.snapshot,
            apply=True,
            force_discovery=force_discovery,
            formula_executor=self.formula_executor,
        )
        published_version = result.get("application", {}).get("publication", {}).get("version", previous)
        if published_version != previous:
            self.refresh()
        return result
