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
- `errors.py` — каталог кодов ошибок (ErrorSpec/ERROR_CATALOG): единый источник
  правды о смыслах и recovery; KNOWN_ERROR_CODES скриптов генерируется отсюда.
- `issues.py` — язык диагностики валидации (модели) + рантайм-контракты движка
  (TypedDict: ExecutionResult/ParserMatch/DispatchResult).

Импорты всего сразу — отсюда, из `__init__`; отдельные группы — из подмодулей.
"""
from .primitives import CONFIDENCE, NAME, PARSER_ID, RegistryModel, canonical_hash
from .analysis import FindingEvidence, TraceAnalysisReport, TypedFinding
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
from .case import CaseForm, ObservationCase
from .requirements import ExtractionContract, ExtractionGolden, ExtractionRequirement, ExtractionTransition
from .coordinated import (
    CoordinatedApplicability,
    CoordinatedCapture,
    CoordinatedCapturePath,
    CoordinatedCefExtraction,
    CoordinatedEnvelopeAlternative,
    CoordinatedExtractionPayload,
    CoordinatedKeyValueExtension,
    CoordinatedProbeEnvelope,
)
from .errors import ERROR_CATALOG, ErrorSpec, explain_error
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
    # read-only trace analysis
    "FindingEvidence",
    "TypedFinding",
    "TraceAnalysisReport",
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
    # durable reverse requirements
    "ExtractionContract",
    "ExtractionGolden",
    "ExtractionRequirement",
    "ExtractionTransition",
    # исследование и вердикт LLM
    "StructureNode",
    "FormatFeature",
    "Pitfall",
    "Uncertainty",
    "ResearchReport",
    "ParserResponse",
    # каталог кодов ошибок
    "ErrorSpec",
    "ERROR_CATALOG",
    "explain_error",
    # форма наблюдения
    "CaseForm",
    "ObservationCase",
    # coordinated extraction payload
    "CoordinatedApplicability",
    "CoordinatedCapture",
    "CoordinatedCapturePath",
    "CoordinatedCefExtraction",
    "CoordinatedEnvelopeAlternative",
    "CoordinatedExtractionPayload",
    "CoordinatedKeyValueExtension",
    "CoordinatedProbeEnvelope",
]
