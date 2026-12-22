"""SQLAlchemy records for external runtime runs and their stage attempts."""

from sqlalchemy import ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .db import JSON_VALUE


class Base(DeclarativeBase):
    """Gateway-owned schema base."""


class RuntimeRunRecord(Base):
    """One durable external request, independent of agent-local cases and research."""

    __tablename__ = "runtime_gateway_runs"

    runtime_run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    raw_sha256: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(16))
    authoring: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), index=True)
    parser_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    error: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    created_at: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(Text)
    finished_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class RuntimeStageRecord(Base):
    """One upstream attempt with allowlisted links and a terminal state."""

    __tablename__ = "runtime_gateway_stage_runs"
    __table_args__ = (
        UniqueConstraint("runtime_run_id", "stage", "attempt", name="uq_runtime_stage_attempt"),
        Index("ix_runtime_stage_run", "runtime_run_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    runtime_run_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("runtime_gateway_runs.runtime_run_id", ondelete="CASCADE"),
    )
    stage: Mapped[str] = mapped_column(String(48))
    attempt: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    agent_case_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    research_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    release: Mapped[int | None] = mapped_column(Integer, nullable=True)
    open_feedback: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    started_at: Mapped[str] = mapped_column(Text)
    finished_at: Mapped[str | None] = mapped_column(Text, nullable=True)
