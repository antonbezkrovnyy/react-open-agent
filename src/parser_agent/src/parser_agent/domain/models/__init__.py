"""Модели домена — весь словарь parser_agent, файл = назначение:

- `primitives.py` — фундамент: `RegistryModel` (лишние поля запрещены),
  `canonical_hash` (отпечаток по содержимому), паттерны `NAME`/`PARSER_ID`,
  шкала `CONFIDENCE`.
- `registry.py` — ядро реестра: кирпичики (Literal/Atom/Composite), слои,
  ParserDefinition, RegistrySnapshot. «Чистый смысл» парсер-агента.
- `research.py` — модели для результатов работы LLM: ResearchReport (и его части),
  ParserResponse (вердикт агента).
- `contracts.py` — контракт выхода парсера (производная модель, считается кодом).
- `tool_results.py` — конверт результатов тулов агента.
- `issues.py` — язык диагностики валидации (модели) + рантайм-контракты движка
  (TypedDict: ExecutionResult/ParserMatch/DispatchResult).

Импорты всего сразу — отсюда, из `__init__`; отдельные группы — из подмодулей.
"""
from .primitives import CONFIDENCE, NAME, PARSER_ID, RegistryModel, canonical_hash
from .registry import (
    Atom,
    CaptureCondition,
    CodecLayer,
    Composite,
    EvidenceCase,
    FieldSpec,
    Layer,
    LayerBase,
    Literal,
    ParserDefinition,
    PatternLayer,
    RegistrySnapshot,
    SourceRef,
    make_layer,
)
from .research import (
    FormatFeature,
    ParserResponse,
    Pitfall,
    ResearchReport,
    StructureNode,
    Uncertainty,
)

__all__ = [
    "CONFIDENCE",
    "NAME",
    "PARSER_ID",
    "RegistryModel",
    "canonical_hash",
    # ядро реестра
    "Literal",
    "Atom",
    "Composite",
    "FieldSpec",
    "SourceRef",
    "LayerBase",
    "PatternLayer",
    "CodecLayer",
    "Layer",
    "make_layer",
    "EvidenceCase",
    "CaptureCondition",
    "ParserDefinition",
    "RegistrySnapshot",
    # исследование и вердикт LLM
    "StructureNode",
    "FormatFeature",
    "Pitfall",
    "Uncertainty",
    "ResearchReport",
    "ParserResponse",
]
