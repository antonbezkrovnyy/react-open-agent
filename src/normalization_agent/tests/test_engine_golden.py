"""Golden на полный результат движка (DESIGN_agent-parity, фаза 2).

Детерминизм пинится и поведенчески (двойные прогоны равны, test_normalization),
но здесь запечатан ВЕСЬ NormalizationResult: normalized, lineage,
unused_captures, errors, parser_trace. Любая правка движка видна как diff
фикстуры — перезапись только осознанно.

Перезапись goldens: $env:NORMALIZATION_WRITE_ENGINE_GOLDENS="1"; uv run pytest tests/test_engine_golden.py
"""
import json
import os
from pathlib import Path

from normalization_agent.engine.normalize import normalize
from tests.test_normalization import RAW, runtime_snapshot

GOLDEN_ROOT = Path(__file__).resolve().parent / "fixtures" / "engine"


def golden(name: str, payload: dict) -> None:
    path = GOLDEN_ROOT / name
    serialized = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    if os.getenv("NORMALIZATION_WRITE_ENGINE_GOLDENS") == "1":
        GOLDEN_ROOT.mkdir(parents=True, exist_ok=True)
        path.write_text(serialized + "\n", encoding="utf-8")
        return
    assert path.exists(), f"{name}: golden отсутствует (запиши NORMALIZATION_WRITE_ENGINE_GOLDENS=1)"
    assert serialized + "\n" == path.read_text(encoding="utf-8"), (
        f"{name}: результат движка изменился — перечитай diff и перезапиши golden осознанно"
    )


def test_normalize_full_result_golden():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    result = normalize(parser_snapshot, normalization_snapshot, "test.auth", RAW)
    assert result.ok is True
    golden("normalize_result.json", result.model_dump(mode="json"))
