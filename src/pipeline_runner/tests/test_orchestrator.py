"""Orchestrator: budget, per-family locks, resume, honest failure recording."""

import asyncio
from pathlib import Path

import pytest

from pipeline_runner.client import AgentClient, ExponentialBackoff
from pipeline_runner.config import Settings
from pipeline_runner.corpus import load_corpus
from pipeline_runner.journal import Journal
from pipeline_runner.orchestrator import ConcurrencyTracker, Orchestrator


def make_settings(tmp_path: Path, **overrides) -> Settings:
    values = {
        "concurrency": 3,
        "parser_workers": 4,
        "batch_size": 2,
        "journal_dir": str(tmp_path / "journal"),
        "max_family_retries": 1,
    }
    values.update(overrides)
    return Settings(**values)  # pyright: ignore[reportCallIssue]


def make_clients() -> tuple[AgentClient, AgentClient, AgentClient]:
    backoff = ExponentialBackoff(base_seconds=0.001, max_seconds=0.002)
    parser = AgentClient("parser", "http://test", None, 1.0, 1.0, backoff, 0)
    normalization = AgentClient("normalization", "http://test", None, 1.0, 1.0, backoff, 0)
    taxonomy = AgentClient("taxonomy", "http://test", None, 1.0, 1.0, backoff, 0)
    return parser, normalization, taxonomy


def write_corpus(tmp_path: Path, families: int, lines_per_family: int) -> Path:
    file = tmp_path / "corpus.log"
    raw_lines = []
    for family in range(families):
        for index in range(lines_per_family):
            raw_lines.append(f"<13>Jan  1 00:00:0{family % 10} host app{family}: f{family}={index} x={index}")
    file.write_text("\n".join(raw_lines) + "\n", encoding="utf-8")
    return file


class Counters:
    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0

    async def tick(self) -> None:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.01)
        self.active -= 1


async def test_family_pipeline_and_budget(tmp_path: Path):
    settings = make_settings(tmp_path, concurrency=3)
    parser, normalization, taxonomy = make_clients()
    counters = Counters()
    file = write_corpus(tmp_path, families=3, lines_per_family=2)
    corpus = load_corpus(file)
    line_family = {line.number: line.family_id for line in corpus.lines}
    raw_family = {line.raw: line.family_id for line in corpus.lines}

    def line_family_by_raw(raw: str) -> str:
        return raw_family[raw]

    state: dict[str, bool] = {}
    seen_research: list[str] = []

    async def parser_post(path, payload, *, research=False):
        family = line_family_by_raw(payload["raw"])
        if path == "/v1/research":
            seen_research.append(path)
            state[f"parser_{family}"] = True
            await counters.tick()
            return {"ok": True}
        if payload["raw"].endswith("x=0") and not state.get(f"parser_{family}"):
            return {"ok": False, "dispatch_status": "unknown"}
        return {"ok": True, "dispatch_status": "covered", "parser_id": "p.a", "parser_release": 1, "captures": {}}

    async def norm_post(path, payload, *, research=False):
        family = line_family_by_raw(payload["raw"])
        if path == "/v1/research":
            seen_research.append(path)
            state[f"norm_{family}"] = True
            await counters.tick()
            return {"ok": True}
        if not state.get(f"norm_{family}"):
            return {"ok": False, "error": "normalization_profile_not_found"}
        return {"ok": True, "parser_release": payload["parser_release"], "normalization_release": 1}

    async def tax_post(path, payload, *, research=False):
        family = line_family[int(str(payload.get("raw_reference", "")).split("#L")[-1])]
        if path == "/v1/research":
            seen_research.append(path)
            state[f"tax_{family}"] = True
            await counters.tick()
            return {"ok": True}
        if not state.get(f"tax_{family}"):
            return {"ok": False, "error": "taxonomy_mapping_not_found"}
        return {"ok": True}

    parser.post = parser_post  # type: ignore[method-assign]
    normalization.post = norm_post  # type: ignore[method-assign]
    taxonomy.post = tax_post  # type: ignore[method-assign]

    orchestrator = Orchestrator(settings, parser, normalization, taxonomy, Journal(tmp_path / "j.jsonl"), "run1")
    summary = await orchestrator.run_corpus(corpus)

    assert summary["families_ok"] == 3
    assert summary["covered"] == 6
    assert summary["normalized"] == 6
    assert summary["mapped"] == 6
    assert summary["llm_calls"] == 9  # parser + normalization + taxonomy research на каждое семейство
    assert len(seen_research) == 9
    assert counters.max_active <= settings.concurrency
    assert summary["concurrency"]["max_concurrent"] >= 2  # семейства реально перекрываются


async def test_normalization_follows_line_coverer_not_representative(tmp_path: Path):
    """A family may span lines that dispatch to sibling parsers (evolution splits shapes).

    Each line must be normalized against its own coverer: proving the representative's
    parser against a foreign raw is the composite_mismatch dead end that burned family
    retries in the cisco run (families 6d6db662/61e0feb0/0884dd1b/cde7e5ef).
    """
    settings = make_settings(tmp_path, max_family_retries=0)
    parser, normalization, taxonomy = make_clients()
    file = write_corpus(tmp_path, families=1, lines_per_family=2)
    corpus = load_corpus(file)
    normalize_parsers: dict[int, str] = {}

    async def parser_post(path, payload, *, research=False):
        if path == "/v1/research":
            return {"ok": True}
        parser_id = "p.a" if str(payload.get("raw", "")).endswith("x=0") else "p.b"
        return {"ok": True, "dispatch_status": "covered", "parser_id": parser_id, "parser_release": 1, "captures": {}}

    async def norm_post(path, payload, *, research=False):
        if path == "/v1/research":
            return {"ok": True}
        number = 1 if str(payload.get("raw", "")).endswith("x=0") else 2
        normalize_parsers[number] = str(payload["parser_id"])
        return {"ok": True, "parser_release": payload["parser_release"], "normalization_release": 1}

    async def tax_post(path, payload, *, research=False):
        if path == "/v1/research":
            return {"ok": True}
        return {"ok": True}

    parser.post = parser_post  # type: ignore[method-assign]
    normalization.post = norm_post  # type: ignore[method-assign]
    taxonomy.post = tax_post  # type: ignore[method-assign]

    orchestrator = Orchestrator(settings, parser, normalization, taxonomy, Journal(tmp_path / "j.jsonl"), "run-coverer")
    summary = await orchestrator.run_corpus(corpus)

    assert summary["families_ok"] == 1
    assert normalize_parsers == {1: "p.a", 2: "p.b"}


async def test_resume_skips_completed_families(tmp_path: Path):
    settings = make_settings(tmp_path)
    parser, normalization, taxonomy = make_clients()
    journal = Journal(tmp_path / "resume.jsonl")
    file = write_corpus(tmp_path, families=1, lines_per_family=1)
    corpus = load_corpus(file)
    journal.append({"event": "family_done", "family_id": corpus.families[0]})
    orchestrator = Orchestrator(settings, parser, normalization, taxonomy, journal, "run2")

    async def post(path, payload, *, research=False):
        raise AssertionError("completed family must not be re-executed")

    parser.post = post  # type: ignore[method-assign]
    normalization.post = post  # type: ignore[method-assign]
    taxonomy.post = post  # type: ignore[method-assign]
    summary = await orchestrator.run_corpus(corpus)
    assert summary["families_resumed"] == 1
    assert summary["families_run"] == 0


async def test_family_failure_is_recorded_honestly(tmp_path: Path):
    settings = make_settings(tmp_path, max_family_retries=1)
    parser, normalization, taxonomy = make_clients()

    async def parser_post(path, payload, *, research=False):
        if path == "/v1/research":
            return {"ok": True}
        return {"ok": False, "dispatch_status": "unknown"}

    async def other_post(path, payload, *, research=False):
        raise AssertionError("normalization/taxonomy must not be reached")

    parser.post = parser_post  # type: ignore[method-assign]
    normalization.post = other_post  # type: ignore[method-assign]
    taxonomy.post = other_post  # type: ignore[method-assign]

    file = write_corpus(tmp_path, families=1, lines_per_family=1)
    corpus = load_corpus(file)
    journal = Journal(tmp_path / "fail.jsonl")
    orchestrator = Orchestrator(settings, parser, normalization, taxonomy, journal, "run3")
    summary = await orchestrator.run_corpus(corpus)
    assert summary["families_ok"] == 0
    assert summary["failed_families"], "failed family must be reported"
    assert summary["ok"] is False
    assert any(event["event"] == "family_failed" for event in journal.events())


async def test_strip_volatile_ignores_build_metadata():
    """Event hashes compare semantics: release numbers move with every publication."""

    from pipeline_runner.orchestrator import _strip_volatile

    event = {
        "ok": True,
        "result": {
            "core": {"event_type": ["network_flow_denied"]},
            "applied_modules": [{"name": "origin_v1"}],
            "lineage": [{"field": "core.record_id"}],
            "releases": {"factory_release": 76, "normalization_release": 37},
        },
        "runtime_run_id": "run-x",
    }
    stripped = _strip_volatile(event)
    assert stripped["result"] == {
        "core": {"event_type": ["network_flow_denied"]},
        "applied_modules": [{"name": "origin_v1"}],
        "lineage": [{"field": "core.record_id"}],
    }
    assert "runtime_run_id" not in stripped
    # Events without a releases block pass through unchanged.
    bare = {"ok": True, "result": {"core": {}}}
    assert _strip_volatile(bare) == bare


async def test_concurrency_tracker_stats():
    tracker = ConcurrencyTracker()
    async with tracker.span():
        async with tracker.span():
            await asyncio.sleep(0.01)
    stats = tracker.stats()
    assert stats["calls"] == 2
    assert stats["max_concurrent"] == 2
    assert stats["avg_concurrent"] > 0


@pytest.mark.parametrize("baseline_present", [True, False])
def test_replay_report_detects_mismatch(tmp_path: Path, baseline_present: bool):
    from pipeline_runner.report import replay_report

    journal = Journal(tmp_path / "r.jsonl")
    journal.append({"event": "line_result", "line_number": 1, "parse_hash": "a", "normalized_hash": "b", "event_hash": "c"})
    baseline = journal.line_results()
    results = {1: {"parse_hash": "a", "normalized_hash": "b", "event_hash": "c" if baseline_present else "CHANGED"}}
    report = replay_report(journal, baseline, results)
    assert report["deterministic"] is baseline_present


async def test_native_errors_list_and_release_retry(tmp_path: Path):
    """Native agents answer with NormalizationResult.errors; the runner reads them and re-reads releases."""
    settings = make_settings(tmp_path, max_family_retries=0)
    parser, normalization, taxonomy = make_clients()
    state = {"norm": False}
    normalize_calls: list[int] = []
    parse_calls = {"n": 0}

    async def parser_post(path, payload, *, research=False):
        if path == "/v1/research":
            return {"ok": True}
        parse_calls["n"] += 1
        release = 2 if parse_calls["n"] <= 2 else 7  # representative parse, first line parse, then a re-read
        return {"ok": True, "dispatch_status": "covered", "parser_id": "p.a", "parser_release": release, "captures": {}}

    async def norm_post(path, payload, *, research=False):
        if path == "/v1/maintenance/refresh-parser-pins":
            state["refreshed"] = True
            return {"ok": True, "status": "refreshed"}
        if path == "/v1/research":
            state["norm"] = True
            return {"ok": True}
        normalize_calls.append(int(payload["parser_release"]))
        if not state["norm"]:
            return {"ok": False, "errors": ["normalization_profile_not_found"], "parser_release": 2}
        if payload["parser_release"] != 7 and not state.get("refreshed"):
            return {"ok": False, "errors": ["parser_release_mismatch:expected=7"], "parser_release": 7}
        return {"ok": True, "parser_release": 7, "normalization_release": 1}

    async def tax_post(path, payload, *, research=False):
        if path == "/v1/research":
            state["tax"] = True
            return {"ok": True}
        if not state.get("tax"):
            # Factory map failures carry code:detail strings in the errors list.
            return {"ok": False, "errors": ["factory_mapping_not_found:p.a:12"]}
        return {"ok": True}

    parser.post = parser_post  # type: ignore[method-assign]
    normalization.post = norm_post  # type: ignore[method-assign]
    taxonomy.post = tax_post  # type: ignore[method-assign]

    file = write_corpus(tmp_path, families=1, lines_per_family=1)
    corpus = load_corpus(file)
    orchestrator = Orchestrator(settings, parser, normalization, taxonomy, Journal(tmp_path / "e.jsonl"), "run4")
    summary = await orchestrator.run_corpus(corpus)
    assert summary["families_ok"] == 1
    assert normalize_calls == [2, 2, 7]  # profile research fired on the errors list, then release was re-read
    assert summary["normalized"] == 1 and summary["mapped"] == 1
    assert state.get("tax"), "code:detail map error must trigger taxonomy research"
