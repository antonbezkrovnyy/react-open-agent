from contextlib import contextmanager
from typing import Literal, cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from parser_agent.domain.models import FieldSpec, ParserResponse, RegistrySnapshot, ResearchReport
from parser_agent.domain.models.requirements import ExtractionRequirement
from parser_agent.engine import compact_snapshot, execute_observation, execute_parser
from parser_agent.engine.fields import field_type_error
from parser_agent.services import exchange as exchange_service
from parser_agent.services.publication import publish_draft as publish_release
from parser_agent.services.publication import with_evidence_history as merge_release_history
from parser_agent.services.research import save_research as save_research_result
from parser_agent.storage import (
    drafts,
    dream_artifacts,
    dream_runs,
    feedback as feedback_repository,
    ingestion,
    localization,
    releases,
    research,
    trace_analysis as analysis_repository,
)
from parser_agent.storage.db import SessionFactory, database_url, engine_for
from parser_agent.storage.models import (
    Base as Base,
    DraftRecord as DraftRecord,
    ReleaseRecord as ReleaseRecord,
    ResearchRecord as ResearchRecord,
    SemanticEmbeddingRecord,
)
from parser_agent.services.semantic import index_snapshot as _index_snapshot


ParserFieldType = Literal["string", "integer", "ip", "hex", "timestamp", "boolean", "json"]


def _same_value(left: object, right: object) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same_value(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_same_value(a, b) for a, b in zip(left, right))
    return type(left) is type(right) and left == right


def _contract_type_matches(value: object, expected: str) -> bool:
    if expected == "number":
        if isinstance(value, bool):
            return False
        if isinstance(value, (int, float)):
            return True
        if isinstance(value, str):
            try:
                float(value)
                return True
            except ValueError:
                return False
        return False
    if expected not in {"string", "integer", "ip", "hex", "timestamp", "boolean", "json"}:
        return False
    return field_type_error(
        FieldSpec(name="requirement", source="$.requirement", type=cast(ParserFieldType, expected)),
        value,
    ) is None


class RuntimeParser:
    """Stateless deterministic parser runtime over the active persistent registry.

    The shared instance below is safe across entry points: every operation resolves
    current database state and no request or release snapshot is cached here.
    """

    Base = Base
    Session = Session
    DraftRecord = DraftRecord
    ReleaseRecord = ReleaseRecord
    ResearchRecord = ResearchRecord
    SemanticEmbeddingRecord = SemanticEmbeddingRecord
    compact_snapshot = staticmethod(compact_snapshot)
    execute_observation = staticmethod(execute_observation)
    execute_parser = staticmethod(execute_parser)

    def engine(self):
        return engine_for(database_url())

    def ensure_schema(self) -> None:
        SessionFactory(target_engine=self.engine(), session_class=Session).ensure_schema()

    def _factory(self) -> SessionFactory:
        return SessionFactory(
            target_engine=self.engine(),
            session_class=Session,
            schema_initializer=self.ensure_schema,
        )

    @contextmanager
    def session_scope(self):
        with self._factory().session_scope() as session:
            yield session

    def save_draft(self, snapshot: RegistrySnapshot, base_release: int | None = None) -> dict:
        with self.session_scope() as session:
            return drafts.save_draft(session, snapshot, base_release)

    def get_draft(self, draft_id: str) -> dict | None:
        with Session(self.engine()) as session:
            return drafts.get_draft(session, draft_id)

    def cleanup_drafts(self) -> dict:
        with self.session_scope() as session:
            return drafts.delete_published(session)

    def load_active(self) -> RegistrySnapshot:
        self.ensure_schema()
        with Session(self.engine()) as session:
            return releases.load_active(session)

    def load_release(self, version: int) -> RegistrySnapshot | None:
        with Session(self.engine()) as session:
            return releases.load_release(session, version)

    def parse(self, raw: str, parser_id: str | None = None) -> dict:
        """Execute the active registry synchronously without creating an authoring case."""
        snapshot = self.load_active()
        if parser_id is None:
            result = self.execute_observation(snapshot, raw)
        else:
            parser = next((item for item in snapshot.parsers if item.parser_id == parser_id), None)
            if parser is None:
                result = {
                    "status": "rejected",
                    "dispatch_status": "unknown",
                    "ok": False,
                    "raw": raw,
                    "parser_id": parser_id,
                    "captures": {},
                    "residual": raw,
                    "trace": [],
                    "error": "parser_not_found",
                    "matches": [],
                }
            else:
                executed = self.execute_parser(snapshot, parser, raw)
                result = {
                    "status": "parsed" if executed["ok"] else "rejected",
                    "dispatch_status": "covered" if executed["ok"] else "unknown",
                    "ok": executed["ok"],
                    "raw": raw,
                    "parser_id": parser_id,
                    "captures": executed["captures"],
                    "residual": executed["residual"],
                    "trace": executed["trace"],
                    "error": executed["error"],
                }
        return {**result, "parser_release": snapshot.version}

    def replay_extraction_requirement(self, current: ExtractionRequirement, parser_release: int) -> dict:
        """Replay every golden case and validate the requested extraction contract."""
        cases = []
        for golden in current.golden_tests:
            parsed = self.parse(golden.raw, current.parser_id)
            captures = parsed.get("captures", {})
            if not parsed.get("ok"):
                return {"ok": False, "error": "requirement_replay_failed", "case": golden.raw, "parse": parsed}
            if parsed.get("parser_release") != parser_release:
                return {
                    "ok": False,
                    "error": "requirement_release_mismatch",
                    "expected": parser_release,
                    "actual": parsed.get("parser_release"),
                }
            for field, expected in golden.expected.items():
                if field not in captures or not _same_value(captures[field], expected):
                    return {
                        "ok": False,
                        "error": "requirement_replay_failed",
                        "case": golden.raw,
                        "field": field,
                        "expected": expected,
                        "actual": captures.get(field),
                    }
            value = captures.get(current.field)
            if value is None and not current.expected_contract.nullable:
                return {"ok": False, "error": "requirement_replay_failed", "case": golden.raw}
            if value is not None:
                if not _contract_type_matches(value, current.expected_contract.type):
                    return {
                        "ok": False,
                        "error": "requirement_replay_failed",
                        "case": golden.raw,
                        "field": current.field,
                        "expected": current.expected_contract.type,
                        "actual": value,
                    }
                minimum = current.expected_contract.minimum
                maximum = current.expected_contract.maximum
                if (minimum is not None or maximum is not None) and not isinstance(value, (int, float)):
                    return {"ok": False, "error": "requirement_replay_failed", "case": golden.raw}
                if minimum is not None and value < minimum or maximum is not None and value > maximum:
                    return {"ok": False, "error": "requirement_replay_failed", "case": golden.raw}
            cases.append({"raw": golden.raw, "captures": captures, "expected": golden.expected})
        return {
            "ok": True,
            "parser_release": parser_release,
            "readback": {"cases": cases, "errors": []},
        }

    def with_evidence_history(self, snapshot: RegistrySnapshot) -> RegistrySnapshot:
        return merge_release_history(self._factory(), snapshot)

    def publish_draft(self, draft_id: str) -> dict:
        return publish_release(self._factory(), draft_id, _index_snapshot)

    def counts(self) -> dict:
        snapshot = self.load_active()
        return {
            "release": snapshot.version,
            "literals": len(snapshot.literals),
            "atoms": len(snapshot.atoms),
            "composites": len(snapshot.composites),
            "parsers": len(snapshot.parsers),
            "families": len({item.family for item in snapshot.parsers}),
            "semantic_embeddings": self.semantic_count(),
            **self.feedback_counts(),
        }

    def report_feedback(
        self,
        category: str,
        summary: str,
        evidence: list[str] | None = None,
        blocking: bool = False,
        agent: str = "parser",
        target_agent: str = "",
        proposed_contract: str = "",
        details: dict | None = None,
    ) -> dict:
        with self.session_scope() as session:
            return feedback_repository.report_feedback(
                session,
                category,
                summary,
                evidence,
                blocking,
                agent,
                target_agent,
                proposed_contract,
                details,
            )

    def list_feedback(
        self,
        status: str | None = "open",
        agent: str | None = None,
        target_agent: str = "",
        category: str = "",
        query: str = "",
        inbox: bool = False,
    ) -> list[dict]:
        with Session(self.engine()) as session:
            return feedback_repository.list_feedback(session, status, agent, target_agent, category, query, inbox)

    def resolve_feedback(self, feedback_id: int, resolution: str) -> dict:
        with self.session_scope() as session:
            return feedback_repository.resolve_feedback(session, feedback_id, resolution)

    def list_exchange_messages(
        self,
        *,
        status: str | None = "open",
        recipient: str = "",
        sender: str = "",
        kind: str = "",
    ) -> list[dict]:
        return exchange_service.list_messages(status=status, recipient=recipient, sender=sender, kind=kind)

    def create_extraction_requirement(self, payload: dict) -> dict:
        """Typed parser-owned extraction requirement seam for Normalization.

        Replaces the legacy Exchange mailbox delivery: the requirement is stored in the
        parser's own durable `parser_extraction_requirements` contract and executed via
        `/v1/requirements/{id}/execute`, not as an `ExchangeRequest`.
        """
        from parser_agent.services import requirements as requirement_service

        data = dict(payload)
        if "evidence" not in data:
            data["evidence"] = [
                item["raw"]
                for item in data.get("golden_tests", [])
                if isinstance(item, dict) and isinstance(item.get("raw"), str)
            ]
        requirement = ExtractionRequirement(**data)
        return requirement_service.create_requirement(requirement)

    def get_extraction_requirement(self, requirement_id: str) -> dict | None:
        from parser_agent.services import requirements as requirement_service

        return requirement_service.get_requirement(requirement_id)

    def feedback_counts(self) -> dict:
        open_items = self.list_feedback("open")
        return {
            "open_feedback": len(open_items),
            "blocking_feedback": sum(item["blocking"] for item in open_items),
        }

    def save_research(self, response: ParserResponse, report: ResearchReport | None = None) -> dict:
        return save_research_result(self._factory(), response, report, _index_snapshot)

    def get_research(self, research_id: int) -> dict | None:
        with Session(self.engine()) as session:
            return research.get_research(session, research_id)

    def list_research_records(self) -> list:
        with Session(self.engine()) as session:
            return research.list_research(session)

    def localize_research(self, items: list[dict]) -> dict:
        with self.session_scope() as session:
            for item in items:
                research.update_localization(session, item["research_id"], item["response_ru"], item["report_ru"])
        return {"ok": True, "records": len(items)}

    def english_descriptions(self) -> dict:
        with Session(self.engine()) as session:
            return localization.english_texts(session)

    def save_english_descriptions(self, entries: list[dict]) -> dict:
        with self.session_scope() as session:
            return localization.upsert_english(session, entries)

    def research_count(self) -> int:
        with Session(self.engine()) as session:
            return research.research_count(session)

    def semantic_count(self) -> int:
        with Session(self.engine()) as session:
            # COUNT всегда даёт ровно одну строку (см. storage/research.research_count).
            return session.execute(select(func.count()).select_from(SemanticEmbeddingRecord)).scalar_one()

    def run_dream(self, request=None, raws: list[str] | None = None) -> dict:
        from parser_agent.services.dream import run_dream as _run_dream

        return _run_dream(
            self.load_active(),
            request,
            raws,
            english_texts=self.english_descriptions(),
            research_records=self.list_research_records(),
        )

    def get_dream_run(self, dream_run_id: str) -> dict | None:
        with Session(self.engine()) as session:
            return dream_runs.get_run(session, dream_run_id)

    def list_dream_runs(self, status: str | None = None, limit: int = 50) -> list[dict]:
        with Session(self.engine()) as session:
            return dream_runs.list_runs(session, status=status, limit=limit)

    def get_dream_artifact(self, dream_run_id: str, kind: str) -> dict | None:
        with Session(self.engine()) as session:
            return dream_artifacts.get_artifact(session, dream_run_id, kind)

    def list_dream_artifacts(self, dream_run_id: str) -> list[dict]:
        with Session(self.engine()) as session:
            return dream_artifacts.list_artifacts(session, dream_run_id)

    def persist_observation_trace(self, **trace) -> dict:
        from parser_agent.services import observation_traces

        return observation_traces.save_from_file(**trace)

    def get_observation_trace(self, trace_id: str) -> dict | None:
        from parser_agent.services import observation_traces

        return observation_traces.get(trace_id)

    def list_observation_traces(
        self,
        *,
        include_content: bool = False,
        runtime_run_id: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        from parser_agent.services import observation_traces

        return observation_traces.list_latest(
            per_status=limit,
            include_content=include_content,
            runtime_run_id=runtime_run_id,
        )

    def get_analysis_run(self, analysis_id: str) -> dict | None:
        with Session(self.engine()) as session:
            return analysis_repository.get_run(session, analysis_id)

    def list_analysis_runs(
        self,
        status: str | None = None,
        runtime_run_id: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        with Session(self.engine()) as session:
            return analysis_repository.list_runs(session, status=status, runtime_run_id=runtime_run_id, limit=limit)

    def list_analysis_findings(self, analysis_id: str = "", limit: int = 100) -> list[dict]:
        with Session(self.engine()) as session:
            return analysis_repository.list_findings(session, analysis_id=analysis_id, limit=limit)

    def get_ingestion(self, ingestion_id: str) -> dict | None:
        with Session(self.engine()) as session:
            return ingestion.get(session, ingestion_id)

    def list_ingestion(self, status: str | None = None, limit: int = 100) -> list[dict]:
        with Session(self.engine()) as session:
            return ingestion.list_records(session, status=status, limit=limit)

    def start_case(self, raw: str, base_release: int | None = None) -> dict:
        from parser_agent.services import cases

        return cases.start_case(raw, base_release=base_release)

    def get_case(self, case_id: str) -> dict | None:
        from parser_agent.services import cases

        return cases.get_case(case_id)

    def fill_case(self, case_id: str, **slots) -> dict:
        from parser_agent.services import cases

        return cases.fill_form(case_id, **slots)

    def attach_case_draft(
        self,
        case_id: str,
        draft_id: str,
        *,
        expected_draft_id: str | None = None,
        check_draft_unchanged: bool = False,
    ) -> dict:
        from parser_agent.services import cases

        return cases.attach_draft(
            case_id,
            draft_id,
            expected_draft_id=expected_draft_id,
            check_draft_unchanged=check_draft_unchanged,
        )

    def attach_case_publication(
        self,
        case_id: str,
        draft_id: str,
        release: int,
        *,
        expected_draft_id: str | None = None,
        check_draft_unchanged: bool = False,
    ) -> dict:
        from parser_agent.services import cases

        return cases.attach_publication(
            case_id,
            draft_id,
            release,
            expected_draft_id=expected_draft_id,
            check_draft_unchanged=check_draft_unchanged,
        )

    def case_status(self, case_id: str) -> dict:
        from parser_agent.services import cases

        return cases.case_status(case_id)

    def mp_case_status(self, case_id: str) -> dict:
        from parser_agent.services import cases

        return cases.mp_case_status(case_id)

    def mp_decision(self, case_id: str, formula: str, profile: str) -> Literal["reuse", "new_formula"]:
        from parser_agent.services import cases

        return cases.mp_decision(case_id, formula, profile)

    def mark_case_submitted(self, case_id: str, response) -> dict:
        from parser_agent.services import cases

        return cases.mark_submitted(case_id, response)

    def retire_case(self, case_id: str, *, reason: str = "") -> dict:
        from parser_agent.services import cases

        return cases.retire_case(case_id, reason=reason)

    def attach_case_research(self, case_id: str, research_id: int) -> dict:
        from parser_agent.services import cases

        return cases.attach_research(case_id, research_id)

    def case_was_submitted(self, case_id: str, response) -> bool:
        from parser_agent.services import cases

        return cases.case_was_submitted(case_id, response)

    def apply_compaction(self) -> dict:
        snapshot = self.load_active()
        compacted, compaction = self.compact_snapshot(snapshot)
        if not compaction["changed"]:
            return {"ok": True, "status": "unchanged", "version": snapshot.version, "compaction": compaction}
        if not compaction["equivalence"]["ok"]:
            return {"ok": False, "error": "compaction_equivalence_failed", "compaction": compaction}
        saved = self.save_draft(
            compacted.model_copy(update={"version": 0}),
            base_release=snapshot.version,
        )
        published = self.publish_draft(saved["draft_id"])
        return {**published, "compaction": compaction}


runtime = RuntimeParser()
