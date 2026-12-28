"""Stage orchestration: families in parallel, stages overlapped, shared LLM budget.

Поток данных на семейство: parse (детерминированно) → при unknown — LLM research →
normalize → при profile_not_found — LLM research → map → при mapping_not_found —
LLM research. Семейства независимы и идут параллельно; все LLM-вызовы проходят
через общий бюджет-семафор (≤ 12 на все агенты) и трекер конкурентности.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, cast

from pipeline_runner.client import AgentClient
from pipeline_runner.config import Settings
from pipeline_runner.corpus import Corpus, CorpusLine
from pipeline_runner.journal import Journal

MAPPING_ERRORS = {
    "taxonomy_mapping_not_found",
    "factory_mapping_not_found",
    "factory_active_release_missing",
}


class ConcurrencyTracker:
    """Interval spans of in-flight LLM calls; basis for the utilization report."""

    def __init__(self) -> None:
        self.spans: list[tuple[float, float]] = []
        self.active = 0
        self.max_concurrent_observed = 0
        self.calls = 0

    def span(self) -> "_Span":
        return _Span(self)

    def stats(self) -> dict[str, float | int]:
        if not self.spans:
            return {"max_concurrent": 0, "avg_concurrent": 0.0, "calls": 0, "window_seconds": 0.0}
        start = min(span[0] for span in self.spans)
        end = max(span[1] for span in self.spans)
        window = max(end - start, 1e-9)
        busy = sum(span[1] - span[0] for span in self.spans)
        return {
            "max_concurrent": self.max_concurrent_observed,
            "avg_concurrent": round(busy / window, 3),
            "calls": self.calls,
            "window_seconds": round(window, 3),
        }


class _Span:
    def __init__(self, tracker: ConcurrencyTracker):
        self._tracker = tracker
        self._started = 0.0

    async def __aenter__(self) -> "_Span":
        self._started = asyncio.get_running_loop().time()
        self._tracker.active += 1
        self._tracker.calls += 1
        self._tracker.max_concurrent_observed = max(self._tracker.max_concurrent_observed, self._tracker.active)
        return self

    async def __aexit__(self, *exc: object) -> None:
        ended = asyncio.get_running_loop().time()
        self._tracker.active -= 1
        self._tracker.spans.append((self._started, ended))


class FamilyOutcome:
    """Per-family execution result; ok=False always carries an honest error string."""

    def __init__(self, family_id: str) -> None:
        self.family_id = family_id
        self.ok = False
        self.lines = 0
        self.covered = 0
        self.normalized = 0
        self.mapped = 0
        self.llm_calls = 0
        self.uncovered_lines: list[int] = []
        self.ambiguous_lines: list[int] = []
        self.error: str | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "family_id": self.family_id,
            "ok": self.ok,
            "lines": self.lines,
            "covered": self.covered,
            "normalized": self.normalized,
            "mapped": self.mapped,
            "llm_calls": self.llm_calls,
            "uncovered_lines": self.uncovered_lines[:50],
            "ambiguous_lines": self.ambiguous_lines[:50],
            "error": self.error,
        }


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


class Orchestrator:
    """Parallel family execution with a shared LLM budget and per-stage authoring locks."""

    def __init__(
        self,
        settings: Settings,
        parser: AgentClient,
        normalization: AgentClient,
        taxonomy: AgentClient,
        journal: Journal,
        run_id: str,
        progress: "ProgressReporter | None" = None,
    ):
        self.settings = settings
        self.parser = parser
        self.normalization = normalization
        self.taxonomy = taxonomy
        self.journal = journal
        self.run_id = run_id
        self.progress = progress or ProgressReporter()
        self.budget = asyncio.Semaphore(settings.concurrency)
        self._normalization_pool = asyncio.Semaphore(settings.normalization_workers)
        self._taxonomy_pool = asyncio.Semaphore(settings.taxonomy_workers)
        self._pins_lock = asyncio.Lock()
        self.tracker = ConcurrencyTracker()
        self._family_locks: dict[str, asyncio.Lock] = {}
        self._normalization_locks: dict[str, asyncio.Lock] = {}
        self._taxonomy_locks: dict[str, asyncio.Lock] = {}
        self._fixed_received = "2020-01-01T00:00:00Z"

    async def run_corpus(self, corpus: Corpus, *, authoring: bool = True) -> dict[str, Any]:
        """Run all families; returns the run summary with per-family outcomes."""
        skip = self.journal.completed_families() if authoring else set[str]()
        pending = [family for family in corpus.families if family not in skip]
        self.journal.append({
            "event": "run_started",
            "run_id": self.run_id,
            "file": str(corpus.path),
            "families": len(corpus.families),
            "resumed_families": len(corpus.families) - len(pending),
            "authoring": authoring,
        })
        gate = asyncio.Semaphore(self.settings.parser_workers)
        outcomes: list[FamilyOutcome] = []

        async def guarded(family_id: str) -> None:
            async with gate:
                outcomes.append(await self.run_family(corpus, family_id, authoring=authoring))

        await asyncio.gather(*(guarded(family) for family in pending))
        failed = [outcome.summary() for outcome in outcomes if not outcome.ok]
        concurrency = self.tracker.stats()
        summary = {
            "run_id": self.run_id,
            "file": str(corpus.path),
            "authoring": authoring,
            "families_total": len(corpus.families),
            "families_resumed": len(corpus.families) - len(pending),
            "families_run": len(outcomes),
            "families_ok": sum(1 for outcome in outcomes if outcome.ok),
            "lines_total": sum(outcome.lines for outcome in outcomes),
            "covered": sum(outcome.covered for outcome in outcomes),
            "normalized": sum(outcome.normalized for outcome in outcomes),
            "mapped": sum(outcome.mapped for outcome in outcomes),
            "llm_calls": sum(outcome.llm_calls for outcome in outcomes),
            "uncovered_lines": sorted(line for outcome in outcomes for line in outcome.uncovered_lines),
            "ambiguous_lines": sorted(line for outcome in outcomes for line in outcome.ambiguous_lines),
            "failed_families": failed,
            "concurrency": concurrency,
            "ok": not failed and not summary_uncovered(outcomes),
        }
        self.journal.append({"event": "run_finished", **{key: summary[key] for key in (
            "run_id", "families_ok", "families_run", "lines_total", "covered", "normalized", "mapped",
            "llm_calls", "uncovered_lines", "ambiguous_lines", "ok", "concurrency",
        )}})
        self.progress.line(
            f"run finished: {summary['families_ok']}/{summary['families_run']} families ok, "
            f"{summary['covered']}/{summary['lines_total']} covered, llm={summary['llm_calls']}, "
            f"concurrency avg={concurrency['avg_concurrent']} max={concurrency['max_concurrent']}"
        )
        return summary

    async def run_family(self, corpus: Corpus, family_id: str, *, authoring: bool) -> FamilyOutcome:
        lock = self._family_locks.setdefault(family_id, asyncio.Lock())
        async with lock:
            outcome = FamilyOutcome(family_id)
            batches = corpus.batches(family_id, self.settings.batch_size)
            outcome.lines = sum(len(batch) for batch in batches)
            for attempt in range(self.settings.max_family_retries + 1):
                try:
                    await self._family_once(corpus, family_id, batches, outcome, authoring=authoring)
                    outcome.ok = True
                    self.journal.append({"event": "family_done", "family_id": family_id, **outcome.summary()})
                    self.progress.line(
                        f"family {family_id[:8]} done: {outcome.covered}/{outcome.lines} covered, "
                        f"{outcome.mapped} mapped, llm={outcome.llm_calls}"
                    )
                    return outcome
                except StageError as error:
                    outcome.error = f"{error.stage}:{error.detail}"
                    if attempt >= self.settings.max_family_retries:
                        self.journal.append({"event": "family_failed", "family_id": family_id, **outcome.summary()})
                        self.progress.line(f"family {family_id[:8]} FAILED: {outcome.error}")
                        return outcome
            return outcome

    async def _family_once(
        self,
        corpus: Corpus,
        family_id: str,
        batches: tuple[tuple[CorpusLine, ...], ...],
        outcome: FamilyOutcome,
        *,
        authoring: bool,
    ) -> None:
        representative = batches[0][0].raw
        parsed = await self._parse(representative)
        if parsed.get("dispatch_status") not in {"covered"}:
            if not authoring:
                raise StageError("parser", f"unknown_without_authoring:{parsed.get('error')}")
            research = await self._llm(self.parser, "/v1/research", {"raw": representative})
            if not research.get("ok"):
                raise StageError("parser_research", str(research)[:300])
            outcome.llm_calls += 1
            parsed = await self._parse(representative)
            if parsed.get("dispatch_status") != "covered":
                raise StageError("parser_replay", f"representative_not_covered:{parsed.get('dispatch_status')}")
        parser_id = str(parsed.get("parser_id"))

        for batch in batches:
            for line in batch:
                await self._process_line(corpus, line, parser_id, outcome, authoring=authoring)

    async def _process_line(
        self,
        corpus: Corpus,
        line: CorpusLine,
        parser_id: str,
        outcome: FamilyOutcome,
        *,
        authoring: bool,
    ) -> None:
        parsed = await self._parse(line.raw)
        dispatch = parsed.get("dispatch_status")
        if dispatch == "ambiguous":
            outcome.ambiguous_lines.append(line.number)
            self.journal.append({"event": "line_ambiguous", "line_number": line.number, "family_id": line.family_id})
            return
        if dispatch != "covered":
            outcome.uncovered_lines.append(line.number)
            self.journal.append({
                "event": "line_uncovered", "line_number": line.number, "family_id": line.family_id,
                "dispatch_status": dispatch, "error": parsed.get("error"),
            })
            return
        outcome.covered += 1
        captures: dict[str, Any] = parsed.get("captures") or {}
        parser_release = int(parsed.get("parser_release", 0))
        # A family groups structurally similar lines, but evolution may dispatch its
        # lines to sibling parsers. Normalization and mapping must follow each line's
        # own coverer: proving the representative's parser against a foreign raw is a
        # guaranteed composite_mismatch dead end that burns family retries.
        parser_id = str(parsed.get("parser_id") or parser_id)

        normalized: dict[str, Any] = {}
        researched = False
        for _ in range(3):
            normalized = await self._normalize(line.raw, parser_id, parser_release, captures)
            first = _first_error(normalized)
            if first == "normalization_profile_not_found" or first.startswith("parser_context_not_proven"):
                # Missing profile, or a profile whose evidence predates the parser's current
                # behavior (composite_mismatch): re-author the profile against the current
                # parser and retry. Bounded: one profile research per line.
                if not authoring or researched:
                    raise StageError("normalization", f"profile_missing_or_stale:{parser_id}")
                researched = True
                await self._authoring_normalization(line.raw, parser_id, parser_release, captures, outcome)
                continue
            if not normalized.get("ok") and first.startswith("parser_release_mismatch"):
                # Concurrent parser publishes stale profile pins; re-pin via the maintenance
                # endpoint, then re-prove captures at the current release.
                await self._refresh_parser_pins()
                parsed = await self._parse(line.raw)
                captures = parsed.get("captures") or {}
                parser_release = int(parsed.get("parser_release", 0))
                parser_id = str(parsed.get("parser_id") or parser_id)
                continue
            break
        if not normalized.get("ok"):
            raise StageError("normalization", f"{_first_error(normalized)}:{line.number}")
        outcome.normalized += 1

        event = await self._map(corpus, line, parser_id, parsed, normalized)
        for _ in range(2):
            if event.get("ok"):
                break
            first_map_error = _first_error(event)
            if not first_map_error.startswith((
                "parser_release_mismatch",
                "normalization_release_mismatch",
                "parser_context_not_proven",
            )):
                break
            # Concurrent publishes moved releases/contracts under this line between
            # normalize and map; re-prove captures at the current state and retry.
            parsed = await self._parse(line.raw)
            if parsed.get("dispatch_status") != "covered":
                break
            captures = parsed.get("captures") or {}
            parser_release = int(parsed.get("parser_release", 0))
            parser_id = str(parsed.get("parser_id") or parser_id)
            normalized = await self._normalize(line.raw, parser_id, parser_release, captures)
            if not normalized.get("ok"):
                break
            event = await self._map(corpus, line, parser_id, parsed, normalized)
        if not event.get("ok"):
            first_map_error = _first_error(event)
            if any(first_map_error.startswith(code) for code in MAPPING_ERRORS):
                if not authoring:
                    raise StageError("taxonomy", f"mapping_missing:{parser_id}")
                await self._authoring_taxonomy(line, parser_id, parsed, normalized, outcome)
                event = await self._map(corpus, line, parser_id, parsed, normalized)
        if not event.get("ok"):
            raise StageError("taxonomy", f"{_first_error(event)}:{line.number}")
        outcome.mapped += 1

        self.journal.append({
            "event": "line_result",
            "line_number": line.number,
            "family_id": line.family_id,
            "parser_id": parser_id,
            "parser_release": parser_release,
            "parse_hash": canonical_hash(_strip_volatile(parsed)),
            "normalized_hash": canonical_hash(_strip_volatile(normalized)),
            "event_hash": canonical_hash(_strip_volatile(event)),
        })

    async def _refresh_parser_pins(self) -> None:
        """Single-flight re-pin of normalization profiles after concurrent parser publishes."""
        async with self._pins_lock:
            response = await self.normalization.post("/v1/maintenance/refresh-parser-pins", {})
            if not response.get("ok"):
                raise StageError("normalization_pins", _first_error(response))

    async def _parse(self, raw: str) -> dict[str, Any]:
        return await self.parser.post("/v1/parse", {"raw": raw})

    async def _normalize(self, raw: str, parser_id: str, parser_release: int, captures: dict[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "raw": raw,
            "parser_id": parser_id,
            "parser_release": parser_release,
            "context": self.settings.context(),
            "captures": captures,
        }
        return await self.normalization.post("/v1/normalize", payload)

    async def _map(
        self,
        corpus: Corpus,
        line: CorpusLine,
        parser_id: str,
        parsed: dict[str, Any],
        normalized: dict[str, Any],
    ) -> dict[str, Any]:
        record_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{corpus.path.name}|{line.number}|{line.raw}"))
        payload = {
            "normalization": _normalization_payload(normalized),
            "parser_release": normalized.get("parser_release", parsed.get("parser_release", 0)),
            "normalization_release": normalized.get("normalization_release", 0),
            "record_id": record_id,
            "tenant_id": self.settings.tenant_id,
            "received_timestamp": self._fixed_received,
            "raw_reference": f"{corpus.path.name}#L{line.number}",
        }
        return await self.taxonomy.post("/v1/map", payload)

    async def _authoring_normalization(
        self, raw: str, parser_id: str, parser_release: int, captures: dict[str, Any], outcome: FamilyOutcome,
    ) -> None:
        lock = self._normalization_locks.setdefault(parser_id, asyncio.Lock())
        async with lock:
            async with self._normalization_pool:
                payload = {
                    "raw": raw,
                    "parser_id": parser_id,
                    "parser_release": parser_release,
                    "context": self.settings.context(),
                    "captures": captures,
                }
                research = await self._llm(self.normalization, "/v1/research", payload)
                if not research.get("ok"):
                    raise StageError("normalization_research", str(research)[:300])
                outcome.llm_calls += 1

    async def _authoring_taxonomy(
        self, line: CorpusLine, parser_id: str, parsed: dict[str, Any], normalized: dict[str, Any],
        outcome: FamilyOutcome,
    ) -> None:
        lock = self._taxonomy_locks.setdefault(parser_id, asyncio.Lock())
        async with lock:
            async with self._taxonomy_pool:
                payload = self._taxonomy_research_payload(line, parsed, normalized)
                research = await self._llm(self.taxonomy, "/v1/research", payload)
                if not research.get("ok") and _first_error(research) == "taxonomy_authoring_failed":
                    # build_input re-validates releases at research time; a concurrent publish
                    # between this line's normalize and the research invalidates them. Re-prove
                    # the line once and retry before failing the family.
                    parsed = await self._parse(line.raw)
                    if parsed.get("dispatch_status") == "covered":
                        captures: dict[str, Any] = parsed.get("captures") or {}
                        parser_release = int(parsed.get("parser_release", 0))
                        parser_id = str(parsed.get("parser_id") or parser_id)
                        normalized = await self._normalize(line.raw, parser_id, parser_release, captures)
                        if normalized.get("ok"):
                            payload = self._taxonomy_research_payload(line, parsed, normalized)
                            research = await self._llm(self.taxonomy, "/v1/research", payload)
                if not research.get("ok"):
                    raise StageError("taxonomy_research", str(research)[:300])
                outcome.llm_calls += 1

    def _taxonomy_research_payload(
        self, line: CorpusLine, parsed: dict[str, Any], normalized: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "normalization": _normalization_payload(normalized),
            "parser_release": normalized.get("parser_release", parsed.get("parser_release", 0)),
            "normalization_release": normalized.get("normalization_release", 0),
            "record_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"research|{line.raw}")),
            "tenant_id": self.settings.tenant_id,
            "received_timestamp": self._fixed_received,
            "raw_reference": f"{line.family_id}#L{line.number}",
        }

    async def _llm(self, client: AgentClient, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        async with self.budget:
            async with self.tracker.span():
                return await client.post(path, payload, research=True)


class ProgressReporter:
    """Human-visible progress on stderr; long runs must never look silent."""

    def __init__(self, stream: Any = None):
        import sys

        self._stream = stream or sys.stderr

    def line(self, message: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
        print(f"[{stamp}] {message}", file=self._stream, flush=True)


class StageError(Exception):
    def __init__(self, stage: str, detail: str):
        super().__init__(f"{stage}: {detail}")
        self.stage = stage
        self.detail = detail


def summary_uncovered(outcomes: list[FamilyOutcome]) -> bool:
    return any(outcome.uncovered_lines or outcome.ambiguous_lines for outcome in outcomes)


def _strip_volatile(payload: dict[str, Any]) -> dict[str, Any]:
    stripped = {key: value for key, value in payload.items() if key not in {"runtime_run_id", "trace", "parser_trace"}}
    result = stripped.get("result")
    if isinstance(result, dict) and "releases" in result:
        # Build metadata (release numbers/hashes) moves with every publication; the
        # replay acceptance compares the semantic event: core + applied_modules + lineage.
        inner = cast("dict[str, Any]", result)
        stripped["result"] = {key: value for key, value in inner.items() if key != "releases"}
    return stripped


def _first_error(payload: dict[str, Any]) -> str:
    """Agent failure payloads carry either ``error`` or an ``errors`` list (NormalizationResult)."""

    error = payload.get("error")
    if error:
        return str(error)
    errors: Any = payload.get("errors")
    if isinstance(errors, list) and errors:
        first = cast("Any", errors[0])
        return str(first)
    return "unknown"


def _normalization_payload(normalized: dict[str, Any]) -> dict[str, Any]:
    """NormalizationResult without the API-added release/run wrappers (extra=forbid contract)."""
    wrappers = {"parser_release", "normalization_release", "runtime_run_id"}
    return {key: value for key, value in normalized.items() if key not in wrappers}
