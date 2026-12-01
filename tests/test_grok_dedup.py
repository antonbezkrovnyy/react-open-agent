import json
import os

import pytest

import grok_dedup
import storage


def pattern(name: str) -> dict:
    item = storage.get_grok(name)["pattern"]
    return {
        key: item[key]
        for key in ("name", "definition", "description", "positive_examples", "negative_examples")
    }


def save_family(family_id: str, patterns: list[str], layer_pattern: str, raw: str) -> None:
    storage.save_family(
        family_id,
        1,
        [pattern(name) for name in patterns],
        [{"name": "message", "source": "raw", "pattern": layer_pattern}],
        [{"name": "value", "category": "dynamic", "type": "string", "required": True, "source": "$.value"}],
        [raw],
        {
            "summary": "dedup test family",
            "event_semantics": "synthetic event",
            "envelope_and_payload": "raw message",
            "dispatch": "test family",
            "applicability": "test evidence",
            "exclusions": "other input",
        },
        {
            "summary": "dedup test parser",
            "input_contract": "raw input",
            "layering": "single message layer",
            "output_contract": "value capture",
            "revision_reason": "dedup fixture",
            "regression_and_limitations": "test evidence",
        },
        [],
    )


def test_safe_dedup_remaps_composites_and_preserves_original_backup(tmp_path, monkeypatch):
    baseline = tmp_path / "baseline.db"
    monkeypatch.setenv("RESEARCH_DB", str(baseline))
    for name in ("BASE_ONE", "BASE_TWO"):
        assert storage.save_grok(name, r"[A-Za-z]+", "baseline word", ["alpha"], ["123"])["ok"]

    database = tmp_path / "candidate.db"
    monkeypatch.setenv("RESEARCH_DB", str(database))
    for name in ("DUP_ONE", "DUP_TWO"):
        assert storage.save_grok(name, r"[A-Za-z]+", "duplicate word", ["alpha"], ["123"])["ok"]
    assert storage.save_grok("PAIR", r"%{DUP_ONE}:%{DUP_TWO}", "word pair", ["alpha:beta"], ["alpha"])["ok"]
    save_family("pair", ["DUP_ONE", "DUP_TWO", "PAIR"], "%{PAIR:value}", "alpha:beta")
    original = database.read_bytes()
    dag_adapter = grok_dedup.dag_adapter
    dag_adapter.cached_dag_registry()

    unrelated = tmp_path / "unrelated.db"
    monkeypatch.setenv("RESEARCH_DB", str(unrelated))
    result = grok_dedup.safe_dedup_with_baseline(database, baseline, ["alpha:beta"])

    assert result["ok"] is True
    assert result["accepted"] == {"DUP_ONE": "BASE_ONE", "DUP_TWO": "BASE_ONE"}
    assert result["remaining_patterns"] == 2
    assert database.with_suffix(".pre-dedup.db").read_bytes() == original
    with grok_dedup.active_database(database):
        family = storage.get_family("pair", 1)["family"]
        definitions = {item["name"]: item["definition"] for item in family["patterns"]}
        assert definitions["PAIR"] == r"%{BASE_ONE}:%{BASE_ONE}"
        snapshot = grok_dedup.execution_snapshot(["alpha:beta"])
        assert snapshot["ok"] is True
        assert snapshot["executions"][0][0]["captures"]["value"] == "alpha:beta"
    assert os.environ["RESEARCH_DB"] == str(unrelated)


def test_safe_dedup_rolls_back_corpus_regression(tmp_path, monkeypatch):
    baseline = tmp_path / "baseline.db"
    monkeypatch.setenv("RESEARCH_DB", str(baseline))
    assert storage.save_grok("BASE_ALPHA", r"[A-Za-z]+", "letters", ["alpha"], ["!"])["ok"]

    database = tmp_path / "candidate.db"
    monkeypatch.setenv("RESEARCH_DB", str(database))
    assert storage.save_grok("DUP_ALNUM", r"[A-Za-z0-9]+", "alphanumeric", ["alpha"], ["!"])["ok"]
    save_family("identifier", ["DUP_ALNUM"], "%{DUP_ALNUM:value}", "123")
    original = database.read_bytes()

    result = grok_dedup.safe_dedup_with_baseline(database, baseline, ["123"])

    assert result["ok"] is True
    assert result["accepted"] == {}
    assert result["rejected"] == {"DUP_ALNUM": "BASE_ALPHA"}
    assert result["rejections"]["DUP_ALNUM"]["uncovered"] == [1]
    assert result["rejections"]["DUP_ALNUM"]["execution_differences"][0]["line"] == 1
    assert database.read_bytes() == original
    with grok_dedup.active_database(database):
        assert grok_dedup.execution_snapshot(["123"])["executions"][0][0]["captures"] == {"value": "123"}


def test_safe_dedup_resume_restores_unfinished_step(tmp_path, monkeypatch):
    baseline = tmp_path / "baseline.db"
    monkeypatch.setenv("RESEARCH_DB", str(baseline))
    assert storage.save_grok("BASE_WORD", r"[A-Za-z]+", "letters", ["alpha"], ["123"])["ok"]

    database = tmp_path / "candidate.db"
    monkeypatch.setenv("RESEARCH_DB", str(database))
    assert storage.save_grok("DUP_WORD", r"[A-Za-z]+", "letters", ["alpha"], ["123"])["ok"]
    save_family("word", ["DUP_WORD"], "%{DUP_WORD:value}", "alpha")
    original = database.read_bytes()
    real_snapshot = grok_dedup.execution_snapshot
    calls = 0

    def interrupt_after_change(lines):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt
        return real_snapshot(lines)

    monkeypatch.setattr(grok_dedup, "execution_snapshot", interrupt_after_change)
    with pytest.raises(KeyboardInterrupt):
        grok_dedup.safe_dedup_with_baseline(database, baseline, ["alpha"])
    progress = json.loads(database.with_suffix(".dedup-progress.json").read_text(encoding="utf-8"))
    assert progress["in_progress"] == {"candidate": "DUP_WORD", "target": "BASE_WORD"}
    assert len(grok_dedup.load_patterns(database)) == 1

    monkeypatch.setattr(grok_dedup, "execution_snapshot", real_snapshot)
    result = grok_dedup.safe_dedup_with_baseline(database, baseline, ["alpha"], resume=True)

    assert result["ok"] is True
    assert result["accepted"] == {"DUP_WORD": "BASE_WORD"}
    assert result["remaining_patterns"] == 1
    assert database.with_suffix(".pre-dedup.db").read_bytes() == original
    assert "in_progress" not in json.loads(database.with_suffix(".dedup-progress.json").read_text(encoding="utf-8"))


def test_behavioral_mapping_skips_conflicting_target_name():
    candidates = [
        {
            "name": "BASE_WORD",
            "definition": r"[0-9]+",
            "positive_examples": ["123"],
            "negative_examples": ["alpha"],
        },
        {
            "name": "DUP_WORD",
            "definition": r"[A-Za-z]+",
            "positive_examples": ["alpha"],
            "negative_examples": ["123"],
        },
    ]
    baseline = [
        {
            "name": "BASE_WORD",
            "definition": r"[A-Za-z]+",
            "positive_examples": ["alpha"],
            "negative_examples": ["123"],
        },
        {
            "name": "ALTERNATIVE_WORD",
            "definition": r"[A-Za-z]+",
            "positive_examples": ["alpha"],
            "negative_examples": ["123"],
        },
    ]

    assert grok_dedup.behavioral_mapping(candidates, baseline) == {
        "DUP_WORD": "ALTERNATIVE_WORD",
    }


def test_relaxed_dedup_tries_next_target_after_execution_regression(tmp_path, monkeypatch):
    baseline = tmp_path / "baseline.db"
    monkeypatch.setenv("RESEARCH_DB", str(baseline))
    assert storage.save_grok("BROAD", r"[A-Za-z0-9]+", "broad word", ["alpha"], ["!"])["ok"]
    assert storage.save_grok("NARROW", r"alpha", "literal", ["alpha"], ["!"])["ok"]

    database = tmp_path / "candidate.db"
    monkeypatch.setenv("RESEARCH_DB", str(database))
    assert storage.save_grok("DUP_WORD", r"[A-Za-z]+", "word", ["alpha"], ["!"])["ok"]
    assert storage.save_grok("NARROW", r"alpha", "literal", ["alpha"], ["!"])["ok"]
    save_family("word", ["DUP_WORD", "NARROW"], "%{DUP_WORD:value}", "beta")

    result = grok_dedup.safe_dedup_with_baseline(
        database,
        baseline,
        ["beta"],
        relaxed=True,
    )

    assert result["ok"] is True
    assert result["accepted"]["DUP_WORD"] == "BROAD"
    assert result["rejections"]["DUP_WORD->NARROW"]["uncovered"] == [1]
    with grok_dedup.active_database(database):
        assert grok_dedup.execution_snapshot(["beta"])["executions"][0][0]["captures"] == {"value": "beta"}


def test_safe_prune_removes_unreachable_patterns_without_execution_change(tmp_path, monkeypatch):
    database = tmp_path / "candidate.db"
    monkeypatch.setenv("RESEARCH_DB", str(database))
    assert storage.save_grok("WORD", r"[A-Za-z]+", "word", ["alpha"], ["123"])["ok"]
    assert storage.save_grok("UNUSED", r"[0-9]+", "unused", ["123"], ["alpha"])["ok"]
    save_family("word", ["WORD", "UNUSED"], "%{WORD:value}", "alpha")

    result = grok_dedup.safe_prune_unused(database, ["alpha"])

    assert result == {"removed": 1, "removed_embedded": 1, "remaining_patterns": 1}
    with grok_dedup.active_database(database):
        family = storage.get_family("word", 1)["family"]
        assert [item["name"] for item in family["patterns"]] == ["WORD"]
        assert grok_dedup.execution_snapshot(["alpha"])["ok"] is True


def test_exact_dedup_merges_composites_after_atom_remap(tmp_path, monkeypatch):
    database = tmp_path / "candidate.db"
    monkeypatch.setenv("RESEARCH_DB", str(database))
    for name in ("WORD_ONE", "WORD_TWO"):
        assert storage.save_grok(name, r"[A-Za-z]+", "word", ["alpha"], ["123"])["ok"]
    assert storage.save_grok("PAIR_ONE", r"%{WORD_ONE}", "first", ["alpha"], ["123"])["ok"]
    assert storage.save_grok("PAIR_TWO", r"%{WORD_TWO}", "second", ["alpha"], ["123"])["ok"]
    save_family("word", ["WORD_ONE", "WORD_TWO", "PAIR_ONE", "PAIR_TWO"], "%{PAIR_TWO:value}", "alpha")

    atom_result = grok_dedup.safe_dedup_with_baseline(database, database, ["alpha"])
    assert atom_result["accepted"] == {"WORD_ONE": "WORD_TWO"}
    result = grok_dedup.safe_dedup_exact_duplicates(database, ["alpha"])

    assert result["ok"] is True
    assert result["remaining_patterns"] == 2
    with grok_dedup.active_database(database):
        family = storage.get_family("word", 1)["family"]
        assert family["layers"][0]["pattern"] == "%{PAIR_ONE:value}"
        assert grok_dedup.execution_snapshot(["alpha"])["ok"] is True


def test_composite_dedup_merges_nonidentical_equivalent_definitions(tmp_path, monkeypatch):
    database = tmp_path / "candidate.db"
    monkeypatch.setenv("RESEARCH_DB", str(database))
    assert storage.save_grok("WORD", r"[A-Za-z]+", "word", ["alpha"], ["123"])["ok"]
    assert storage.save_grok("COMPOSITE_ONE", r"%{WORD}", "first", ["alpha"], ["123"])["ok"]
    assert storage.save_grok("COMPOSITE_TWO", r"(?:%{WORD})", "second", ["alpha"], ["123"])["ok"]
    save_family(
        "word",
        ["WORD", "COMPOSITE_ONE", "COMPOSITE_TWO"],
        "%{COMPOSITE_TWO:value}",
        "alpha",
    )

    result = grok_dedup.safe_dedup_with_baseline(
        database,
        database,
        ["alpha"],
        relaxed=True,
        composite_only=True,
    )

    assert result["ok"] is True
    assert result["accepted"] == {"COMPOSITE_ONE": "COMPOSITE_TWO"}
    assert result["remaining_patterns"] == 2
    with grok_dedup.active_database(database):
        assert grok_dedup.execution_snapshot(["alpha"])["executions"][0][0]["captures"] == {"value": "alpha"}
