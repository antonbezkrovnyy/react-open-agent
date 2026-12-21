from normalization_agent.storage.db import Session, engine
from normalization_agent.storage.models import NormalizationDraftRecord, NormalizationReleaseRecord
from normalization_agent.storage.releases import load_active, load_release
from normalization_agent.storage.drafts import get_draft
from normalization_agent.storage.requirements import get_requirement, list_requirements
from parser_agent.services import runtime as registry_storage
from normalization_agent.engine.validate import validate_normalization
from parser_agent.engine import validate_snapshot


class NormalizationRegistryService:
    def __init__(self):
        self._parser_snapshot = None
        self._snapshot = None

    @property
    def parser_snapshot(self):
        if self._parser_snapshot is None:
            self._parser_snapshot = registry_storage.load_active()
        return self._parser_snapshot

    @property
    def snapshot(self):
        if self._snapshot is None:
            self._snapshot = load_active()
        return self._snapshot

    def refresh(self):
        self._parser_snapshot = None
        self._snapshot = None

    def requirements(self, status: str = "", parser_id: str = "") -> dict:
        items = list_requirements(status=status, parser_id=parser_id)
        current_release = self.parser_snapshot.version
        items = [{
            **item,
            "current_parser_release": current_release,
            "stale": item["status"] not in {"active", "rejected"} and item["parser_release"] != current_release,
            "stale_active": item["status"] == "active" and item["parser_release"] != current_release,
        } for item in items]
        return {"items": items, "total": len(items), "current_parser_release": current_release}

    def create_requirement(self, payload: dict) -> dict:
        from normalization_agent.domain.models.requirements import ExtractionRequirement
        from normalization_agent.services.extraction import propose_requirement
        parser_id = payload.get("parser_id", "")
        parser = next((item for item in self.parser_snapshot.parsers if item.parser_id == parser_id), None)
        if parser is None:
            return {"ok": False, "error": "parser_not_found", "parser_id": parser_id}
        data = {
            **payload,
            "family_id": parser.family,
            "base_parser_release": self.parser_snapshot.version,
            "status": "proposed",
        }
        try:
            requirement = ExtractionRequirement.model_validate(data)
        except ValueError as error:
            return {"ok": False, "error": "invalid_requirement", "message": str(error)}
        result = propose_requirement(self.parser_snapshot, requirement)
        if not result.get("ok"):
            return result
        artifact = result["requirement"]
        from parser_agent.services.exchange import normalization_to_parser
        linked = normalization_to_parser(
            "extraction_requirement",
            parser_id,
            f"Normalizer требует синтаксическое поле {artifact['field']}",
            [case["raw"] for case in artifact["golden_tests"]],
            f"Извлечь {artifact['field']} как {artifact['expected_contract']['type']}; golden tests и полная регрессия обязательны.",
            blocking=artifact["impact"]["blocked_records"] > 0,
            details={
                "requirement_id": artifact["requirement_id"],
                "revision": artifact["revision"],
                "source": "normalization_workspace",
                "requirement": artifact,
            },
        )
        return {**result, "feedback_id": linked["id"], "target_agent": "parser"}

    def requirement(self, requirement_id: str) -> dict | None:
        result = get_requirement(requirement_id)
        if result is None:
            return None
        return {
            **result["requirement"].model_dump(mode="json"),
            "created_at": result["created_at"],
            "updated_at": result["updated_at"],
        }

    def requirement_action(self, requirement_id: str, action: str, note: str = "") -> dict:
        from normalization_agent.services import extraction as extraction_requirements
        handlers = {
            "accept": lambda: extraction_requirements.accept_requirement(requirement_id, note),
            "implement": lambda: extraction_requirements.implement_requirement(requirement_id, self.parser_snapshot, note),
            "regression_pass": lambda: extraction_requirements.regression_pass_requirement(requirement_id, self.parser_snapshot, note),
            "activate": lambda: extraction_requirements.activate_requirement(requirement_id, self.parser_snapshot, note),
            "revalidate": lambda: extraction_requirements.revalidate_requirement(requirement_id, self.parser_snapshot, note),
            "reject": lambda: extraction_requirements.reject_requirement(requirement_id, note),
        }
        handler = handlers.get(action)
        if handler is None:
            return {"ok": False, "error": "unknown_requirement_action"}
        return handler()

    def overview(self) -> dict:
        from normalization_agent.services.batch import normalization_queue
        from normalization_agent.storage.feedback import list_feedback
        from normalization_agent.storage.research import list_evidence, research_count
        return {
            "release": self.snapshot.version,
            "parser_release": self.parser_snapshot.version,
            "normalization_fields": len(self.snapshot.normalization_fields),
            "normalization_components": len(self.snapshot.normalization_components),
            "normalization_profiles": len(self.snapshot.normalization_profiles),
            "lookups": len(self.snapshot.lookups),
            "transforms": len(self.snapshot.transforms),
            "evidence": len(list_evidence(limit=100000)),
            "research": research_count(),
            "open_feedback": len(list_feedback("open")),
            "research_queue": len(normalization_queue(self.parser_snapshot, self.snapshot)),
            "drafts_count": len(self.drafts()["items"]),
        }

    def parser_detail(self, parser_id: str) -> dict:
        from normalization_agent.services.workbench import inspect_parser, normalization_work
        return {
            **inspect_parser(self.parser_snapshot, self.snapshot, parser_id),
            "normalization_release": self.snapshot.version,
            "normalization": normalization_work(self.snapshot, parser_id),
        }

    def preview(self, definitions: dict, raw: str, parser_id: str, context: dict) -> dict:
        from normalization_agent.services.workbench import preview
        return preview(self.parser_snapshot, self.snapshot, definitions, parser_id, raw, context)

    def suggest(self, message: str, raw: str, parser_id: str, work: dict, context: dict) -> dict:
        from normalization_agent import agent as normalization_agent
        try:
            return normalization_agent.suggest(
                message,
                raw,
                parser_id,
                work,
                parser_snapshot=self.parser_snapshot,
                normalization_snapshot=self.snapshot,
                context=context,
            )
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}

    def fields(self, query: str = "", mode: str = "hybrid") -> dict:
        from normalization_agent.services.workbench import field_usage, search_fields
        if query.strip():
            return search_fields(self.snapshot, query, mode)
        usage = field_usage(self.snapshot)
        items = [{
            **field.model_dump(mode="json"),
            "parser_ids": usage.get(field.name, []),
        } for field in self.snapshot.normalization_fields]
        return {"mode": "list", "provider_mode": "lexical", "total": len(items), "items": items}

    def components(self, query: str = "", mode: str = "hybrid") -> dict:
        from normalization_agent.services.workbench import search_components
        return search_components(self.snapshot, query, mode)

    def save(self, work: dict) -> dict:
        from normalization_agent.services.workbench import save_work
        return save_work(self.parser_snapshot, self.snapshot, work)

    def drafts(self) -> dict:
        from sqlalchemy import select
        with Session(engine()) as session:
            records = session.scalars(
                select(NormalizationDraftRecord)
                .where(NormalizationDraftRecord.status == "draft")
                .order_by(NormalizationDraftRecord.updated_at.desc())
            ).all()
        return {"items": [{
            "draft_id": record.draft_id,
            "base_release": record.base_release,
            "parser_release": record.parser_release,
            "status": record.status,
            "updated_at": record.updated_at,
            "parser_ids": sorted({profile["parser_id"] for profile in record.payload.get("normalization_profiles", [])}),
        } for record in records]}

    def draft(self, draft_id: str) -> dict | None:
        return get_draft(draft_id)

    def diff(self, draft_id: str) -> dict:
        from normalization_agent.services.workbench import diff_snapshots
        draft = self.draft(draft_id)
        if draft is None:
            return {"ok": False, "error": "normalization_draft_not_found", "draft_id": draft_id}
        return diff_snapshots(self.snapshot, draft["snapshot"], draft_id)

    def validate(self, draft_id: str) -> dict:
        draft = self.draft(draft_id)
        if draft is None:
            return {"ok": False, "error": "normalization_draft_not_found", "draft_id": draft_id}
        parser_report = validate_snapshot(self.parser_snapshot)
        issues = validate_normalization(self.parser_snapshot, draft["snapshot"])
        return {
            "ok": parser_report["ok"] and not issues,
            "issues": [*parser_report["issues"], *issues],
            "evidence": parser_report["evidence"],
            "normalization_evidence": sum(len(profile.evidence) for profile in draft["snapshot"].normalization_profiles),
            "scopes": {
                "parser": parser_report["scopes"],
                "normalization": {"ok": not issues, "checks": ["definitions", "evidence", "lineage", "component_bindings", "parser_release", "parser_schema_version"]},
            },
        }

    def publish(self, draft_id: str) -> dict:
        from normalization_agent.services.workbench import publish_work
        result = publish_work(self.parser_snapshot, draft_id)
        if result.get("ok"):
            self.refresh()
        return result

    def dream_report(self) -> dict:
        from normalization_agent.services.dream import dream_report
        return dream_report(self.parser_snapshot, self.snapshot)

    def dream_replay(self) -> dict:
        from normalization_agent.services.maintenance import semantic_replay_equivalence
        parser_report = validate_snapshot(self.parser_snapshot)
        issues = validate_normalization(self.parser_snapshot, self.snapshot)
        replay = semantic_replay_equivalence(self.parser_snapshot, self.snapshot, self.snapshot)
        return {
            "ok": parser_report["ok"] and not issues and replay["ok"],
            "issues": [*parser_report["issues"], *issues],
            "evidence": parser_report["evidence"],
            "normalization_evidence": sum(len(profile.evidence) for profile in self.snapshot.normalization_profiles),
            "normalization_replay": replay,
            "read_only": True,
            "changed": False,
        }

    def dream_suggest(self, candidate_id: str) -> dict:
        report = self.dream_report()
        candidate = next((item for item in report["candidates"] if item["candidate_id"] == candidate_id), None)
        if candidate is None:
            return {"ok": False, "error": "normalization_dream_candidate_not_found"}
        parser_ids = candidate.get("parser_ids", [])
        if not parser_ids:
            return {"ok": False, "error": "candidate_has_no_parser_scope", "text": "Сначала выберите parser в Normalization workspace; без scoped parser агент не вызывается."}
        parser_id = parser_ids[0]
        parser = next(item for item in self.parser_snapshot.parsers if item.parser_id == parser_id)
        from normalization_agent.services.workbench import normalization_work
        message = (
            "Обработай кандидата Normalizer Dream. Проверяй только Normalization Registry; parser не редактируй. "
            "Дай диагноз, минимальное изменение, риски и проверку через preview/Evidence. Не сохраняй и не публикуй. "
            f"Кандидат: {candidate}"
        )
        return self.suggest(
            message,
            parser.evidence[0].raw,
            parser_id,
            normalization_work(self.snapshot, parser_id),
            {},
        )

    def dream_send_to_parser(self, candidate_id: str) -> dict:
        report = self.dream_report()
        candidate = next((item for item in report["candidates"] if item["candidate_id"] == candidate_id), None)
        if candidate is None:
            return {"ok": False, "error": "normalization_dream_candidate_not_found"}
        if candidate["kind"] != "extraction_requirement":
            return {"ok": False, "error": "not_parser_responsibility", "text": "Этот candidate принадлежит Normalization Registry и не должен превращаться в parser request."}
        parser_ids = candidate.get("parser_ids", [])
        if len(parser_ids) != 1:
            return {"ok": False, "error": "exactly_one_parser_scope_required", "parser_ids": parser_ids}
        parser_id = parser_ids[0]
        if parser_id not in {parser.parser_id for parser in self.parser_snapshot.parsers}:
            return {"ok": False, "error": "parser_not_found", "parser_id": parser_id}
        if not candidate.get("requirement"):
            return {"ok": False, "error": "typed_requirement_payload_required"}
        result = self.create_requirement(candidate["requirement"])
        return {**result, "candidate_id": candidate_id, "parser_id": parser_id}

    def releases(self) -> dict:
        from sqlalchemy import select
        with Session(engine()) as session:
            records = session.scalars(
                select(NormalizationReleaseRecord)
                .order_by(NormalizationReleaseRecord.version.desc())
            ).all()
        return {"items": [{
            "version": record.version,
            "parser_release": record.parser_release,
            "created_at": record.created_at,
            "active": record.version == self.snapshot.version,
            "normalization_fields": len(record.payload.get("normalization_fields", [])),
            "normalization_profiles": len(record.payload.get("normalization_profiles", [])),
        } for record in records]}

    def entities(self, kind: str, query: str = "", mode: str = "hybrid") -> dict:
        from normalization_agent.services.semantic import search_entities
        return search_entities(self.snapshot, query, kind, mode)

    def entity(self, kind: str, entity_id: str) -> dict:
        from normalization_agent.services.semantic import inspect_entity
        return inspect_entity(self.snapshot, kind, entity_id)

    def evidence_list(self, parser_id: str = "", limit: int = 100) -> dict:
        from normalization_agent.storage.research import list_evidence
        items = list_evidence(parser_id, limit)
        return {"ok": True, "items": items, "total": len(items)}

    def evidence(self, evidence_id: str) -> dict | None:
        from normalization_agent.storage.research import get_evidence
        return get_evidence(evidence_id)

    def normalize_evidence(self, evidence_id: str) -> dict:
        from normalization_agent.storage.research import get_evidence
        from normalization_agent.engine.normalize import normalize
        evidence = get_evidence(evidence_id)
        if evidence is None:
            return {"ok": False, "error": "normalization_evidence_not_found", "evidence_id": evidence_id}
        result = normalize(
            self.parser_snapshot,
            self.snapshot,
            evidence["parser_id"],
            evidence["raw"],
            context=evidence["context"],
            captures=evidence["captures"],
            trace=evidence["parser_trace"],
        )
        return {**result.model_dump(mode="json"), "evidence_id": evidence_id}

    def research(self, parser_id: str = "", status: str = "", limit: int = 100) -> dict:
        from normalization_agent.storage.research import list_research
        items = list_research(parser_id, status, limit)
        return {"ok": True, "items": items, "total": len(items)}

    def research_detail(self, research_id: int) -> dict | None:
        from normalization_agent.storage.research import get_research
        return get_research(research_id)

    def feedback(self, status: str | None = "open", category: str = "", query: str = "", target_agent: str = "", own_only: bool = False) -> dict:
        from normalization_agent.storage.feedback import list_feedback
        items = list_feedback(status or None, category, query)
        if target_agent:
            items = [item for item in items if item["target_agent"] == target_agent]
        if own_only:
            items = [item for item in items if not item["target_agent"]]
        categories = sorted({item["category"] for item in list_feedback(None)})
        return {"ok": True, "items": items, "total": len(items), "categories": categories}

    def resolve_feedback(self, feedback_id: int, resolution: str) -> dict:
        from normalization_agent.storage.feedback import resolve_feedback
        return resolve_feedback(feedback_id, resolution)

    def dream_apply(self) -> dict:
        from normalization_agent.entrypoints import dream_runner

        previous = self.snapshot.version
        scheduled = dream_runner.maybe_run(trigger="webui", apply=True, force=True)
        apply_run = next((run for run in reversed(scheduled.get("runs", [])) if run.get("mode") == "apply"), None)
        if apply_run is None:
            return {
                "ok": False,
                "error": "normalization_dream_application_failed",
                "leader": scheduled.get("leader", True),
                "scheduler": scheduled,
            }
        published = apply_run.get("report", {}).get("application", {}).get("publication", {}).get("version", previous)
        if published != previous:
            self.refresh()
        # Keep the historical application report shape while exposing durable
        # scheduling metadata and an honest terminal failure status.
        return {
            **apply_run.get("report", {}),
            "ok": apply_run.get("status") == "succeeded",
            "dream_run_id": apply_run.get("dream_run_id"),
            "status": apply_run.get("status"),
            "scheduler": scheduled,
        }

    def release(self, version: int) -> dict | None:
        snapshot = load_release(version)
        if snapshot is None:
            return None
        return {
            "version": snapshot.version,
            "active": snapshot.version == self.snapshot.version,
            "snapshot": snapshot.model_dump(mode="json"),
        }

    def release_diff(self, version: int) -> dict:
        from normalization_agent.domain.models.registry import NormalizationSnapshot
        from normalization_agent.services.workbench import diff_snapshots
        snapshot = load_release(version)
        if snapshot is None:
            return {"ok": False, "error": "normalization_release_not_found", "version": version}
        previous = load_release(version - 1) or NormalizationSnapshot()
        return diff_snapshots(previous, snapshot, f"normalization-release:{version}")
