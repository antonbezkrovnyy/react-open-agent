"""Durable external runtime runs with sanitized stage links and status history."""

from datetime import datetime, timezone
import hashlib
from uuid import uuid4

from sqlalchemy import func, select

from .db import session_scope
from .models import RuntimeRunRecord, RuntimeStageRecord


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _public_error(body: dict | None) -> dict | None:
    if body is None:
        return None
    error = {
        key: body[key]
        for key in ("error", "stage", "exception_type", "upstream_status")
        if body.get(key) is not None
    }
    if not error and isinstance(body.get("errors"), list):
        error["error"] = next((item for item in body["errors"] if isinstance(item, str)), "stage_failed")
    return error or {"error": "stage_failed"}


class RunStore:
    """Persist runtime identity independently of agent-local registries and research runs."""

    def __init__(self, database_url: str):
        self.database_url = database_url

    def create_run(self, raw: str, *, target: str, authoring: str) -> str:
        runtime_run_id = uuid4().hex
        now = utcnow()
        with session_scope(self.database_url) as session:
            session.add(RuntimeRunRecord(
                runtime_run_id=runtime_run_id,
                raw_sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                target=target,
                authoring=authoring,
                status="running",
                parser_id=None,
                result=None,
                error=None,
                created_at=now,
                updated_at=now,
                finished_at=None,
            ))
        return runtime_run_id

    def start_stage(self, runtime_run_id: str, stage: str) -> int:
        with session_scope(self.database_url) as session:
            attempt = int(session.scalar(
                select(func.coalesce(func.max(RuntimeStageRecord.attempt), 0) + 1).where(
                    RuntimeStageRecord.runtime_run_id == runtime_run_id,
                    RuntimeStageRecord.stage == stage,
                )
            ) or 1)
            session.add(RuntimeStageRecord(
                runtime_run_id=runtime_run_id,
                stage=stage,
                attempt=attempt,
                status="running",
                agent_case_id=None,
                research_id=None,
                release=None,
                open_feedback=None,
                error=None,
                started_at=utcnow(),
                finished_at=None,
            ))
            return int(attempt)

    def _latest_stage(self, session, runtime_run_id: str, stage: str) -> RuntimeStageRecord:
        record = session.scalar(
            select(RuntimeStageRecord)
            .where(
                RuntimeStageRecord.runtime_run_id == runtime_run_id,
                RuntimeStageRecord.stage == stage,
            )
            .order_by(RuntimeStageRecord.id.desc())
            .limit(1)
        )
        if record is None:
            raise RuntimeError(f"runtime_stage_not_started:{runtime_run_id}:{stage}")
        return record

    def complete_stage(self, runtime_run_id: str, stage: str, body: dict) -> None:
        with session_scope(self.database_url) as session:
            record = self._latest_stage(session, runtime_run_id, stage)
            record.status = "succeeded"
            record.agent_case_id = body.get("case_id")
            research_id = body.get("research_id")
            record.research_id = None if research_id is None else str(research_id)
            release = next(
                (
                    body[key]
                    for key in ("active_release", "parser_release", "normalization_release", "taxonomy_release")
                    if isinstance(body.get(key), int)
                ),
                None,
            )
            if release is None:
                factory_result = body.get("result")
                identities = factory_result.get("releases") if isinstance(factory_result, dict) else None
                if isinstance(identities, dict) and isinstance(identities.get("factory_release"), int):
                    release = identities["factory_release"]
            record.release = release
            record.open_feedback = body.get("open_feedback") if isinstance(body.get("open_feedback"), int) else None
            record.error = None
            record.finished_at = utcnow()

    def fail_stage(self, runtime_run_id: str, stage: str, body: dict) -> None:
        with session_scope(self.database_url) as session:
            record = self._latest_stage(session, runtime_run_id, stage)
            record.status = "failed"
            record.error = _public_error(body)
            record.finished_at = utcnow()

    def finish_run(
        self,
        runtime_run_id: str,
        *,
        status: str,
        parser_id: str | None = None,
        result: dict | None = None,
        error: dict | None = None,
    ) -> None:
        now = utcnow()
        with session_scope(self.database_url) as session:
            record = session.get(RuntimeRunRecord, runtime_run_id)
            if record is None:
                raise RuntimeError(f"runtime_run_not_found:{runtime_run_id}")
            record.status = status
            record.parser_id = parser_id
            record.result = result
            record.error = _public_error(error)
            record.updated_at = now
            record.finished_at = now

    def get_run(self, runtime_run_id: str) -> dict | None:
        with session_scope(self.database_url) as session:
            record = session.get(RuntimeRunRecord, runtime_run_id)
            if record is None:
                return None
            stages = session.scalars(
                select(RuntimeStageRecord)
                .where(RuntimeStageRecord.runtime_run_id == runtime_run_id)
                .order_by(RuntimeStageRecord.id)
            ).all()
            return {
                "runtime_run_id": record.runtime_run_id,
                "raw_sha256": record.raw_sha256,
                "target": record.target,
                "authoring": record.authoring,
                "status": record.status,
                "parser_id": record.parser_id,
                "result": record.result,
                "error": record.error,
                "created_at": record.created_at,
                "updated_at": record.updated_at,
                "finished_at": record.finished_at,
                "stages": [
                    {
                        "stage": stage.stage,
                        "attempt": stage.attempt,
                        "status": stage.status,
                        "agent_case_id": stage.agent_case_id,
                        "research_id": stage.research_id,
                        "release": stage.release,
                        "open_feedback": stage.open_feedback,
                        "error": stage.error,
                        "started_at": stage.started_at,
                        "finished_at": stage.finished_at,
                    }
                    for stage in stages
                ],
            }

    def list_runs(self, *, status: str | None = None, limit: int = 50) -> list[dict]:
        with session_scope(self.database_url) as session:
            query = select(RuntimeRunRecord).order_by(RuntimeRunRecord.created_at.desc()).limit(limit)
            if status:
                query = query.where(RuntimeRunRecord.status == status)
            records = session.scalars(query).all()
            return [
                {
                    "runtime_run_id": record.runtime_run_id,
                    "raw_sha256": record.raw_sha256,
                    "target": record.target,
                    "authoring": record.authoring,
                    "status": record.status,
                    "parser_id": record.parser_id,
                    "created_at": record.created_at,
                    "finished_at": record.finished_at,
                }
                for record in records
            ]
