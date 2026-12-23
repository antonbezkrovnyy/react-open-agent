"""Инструмент отчёта по набору EVENTLOG-формул (OpenSpec add-eventlog-normalization, задача 7.1).

Проверка на наборе владельца продукта запускается, только если задан каталог набора:
    EVENTLOG_SET_DIR=tmp/eventlog_set .venv/bin/python -m pytest tests/test_eventlog_set_report.py
"""

import os
import sys
from pathlib import Path

import pytest

from eventlog_fixtures import EVENTLOG_FIXTURES_DIR

sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))

from eventlog_set_report import run  # noqa: E402


def test_report_on_fixtures(tmp_path: Path) -> None:
    summary = run(EVENTLOG_FIXTURES_DIR, tmp_path)

    assert (summary["inputs"], summary["results"]) == (3, 3)
    assert summary["missing_results"] == []
    assert len(summary["success"]) == 3
    assert summary["failure"] == []
    assert (tmp_path / "report.md").exists()


@pytest.mark.infra
@pytest.mark.skipif(not os.environ.get("EVENTLOG_SET_DIR"), reason="EVENTLOG_SET_DIR is not set")
def test_report_on_eventlog_set(tmp_path: Path) -> None:
    set_dir = Path(os.environ["EVENTLOG_SET_DIR"])
    if not any(set_dir.rglob("formula.xp")):
        pytest.skip(f"no formula.xp under {set_dir}")

    summary = run(set_dir, tmp_path)

    assert summary["results"] == summary["inputs"]
    assert summary["missing_results"] == []
    assert summary["in_yaml_without_success"] == []
    assert all(failure["has_xml"] for failure in summary["failure"]), summary["failure"]
