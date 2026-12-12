"""Ядро реестра: кирпичики, слои, парсер, снимок.

Это «чистый смысл» парсер-агента: из чего собирается разбор строк и что считается
корректным парсером. Модели исследования и вердикта LLM — в `research.py`.
"""
from typing import Annotated, Literal as TypingLiteral

from pydantic import Field, model_validator

from .primitives import NAME, PARSER_ID, RegistryModel, canonical_hash


class Literal(RegistryModel):
    """Набор литеральных значений (словарь строк), переиспользуется парсерами."""

    name: str = Field(pattern=NAME.pattern, description="Имя кирпичика — публичный интерфейс для ссылок %{name}")
    values: list[str] = Field(min_length=1, description="Литеральные значения; каждое непустое, все уникальны")
    description: str = Field(default="", description="Человекочитаемое описание")
    negative_examples: list[str] = Field(min_length=1, description="Примеры, которые НЕ совпадают; не пересекаются с values")
    id: str = Field(default="", description="Content-hash; заполняется через identified()")

    @model_validator(mode="after")
    def check_values(self):
        if any(value == "" for value in self.values):
            raise ValueError("literal values must be nonempty")
        if len(set(self.values)) != len(self.values):
            raise ValueError("literal values must be unique")
        if set(self.values).intersection(self.negative_examples):
            raise ValueError("literal values and negative examples must be disjoint")
        return self

    def identified(self) -> "Literal":
        return self.model_copy(update={
            "id": canonical_hash({"name": self.name, "values": self.values}),
        })


class Atom(RegistryModel):
    """Атомарный именованный regex с примерами (не компонуется)."""

    name: str = Field(pattern=NAME.pattern, description="Имя кирпичика")
    pattern: str = Field(min_length=1, description="Regex-паттерн")
    description: str = Field(default="", description="Описание")
    positive_examples: list[str] = Field(min_length=1, description="Примеры, которые совпадают")
    negative_examples: list[str] = Field(min_length=1, description="Примеры, которые НЕ совпадают")
    id: str = Field(default="", description="Content-hash через identified()")

    def identified(self) -> "Atom":
        return self.model_copy(update={
            "id": canonical_hash({"name": self.name, "pattern": self.pattern}),
        })


class Composite(RegistryModel):
    """Композиция кирпичиков в tree-синтаксисе.

    Паттерн допускает только ссылки %{NAME}, группировку (?:...), вариант |,
    опцию ? и повтор {m,n}: сырой текст запрещён, статика выносится в Literal
    и подключается ссылкой. Движок разворачивает паттерн в детерминированное
    дерево разбора (Ref/Seq/Alt/Opt/Repeat) без backtracking.
    """

    name: str = Field(pattern=NAME.pattern, description="Имя кирпичика")
    pattern: str = Field(
        min_length=1,
        description=(
            "Tree-паттерн: только ссылки %{NAME}, группировка (?:...), |, ? и {m,n}; "
            "сырой текст запрещён — статика выносится в Literal."
        ),
    )
    dependencies: dict[str, str] = Field(default_factory=dict, description="Resolved-ссылки на зависимости (заполняется engine)")
    description: str = Field(default="", description="Описание")
    positive_examples: list[str] = Field(min_length=1, description="Примеры, которые совпадают")
    negative_examples: list[str] = Field(min_length=1, description="Примеры, которые НЕ совпадают")
    id: str = Field(default="", description="Content-hash через identified()")

    def identified(self) -> "Composite":
        return self.model_copy(update={
            "id": canonical_hash({
                "name": self.name,
                "pattern": self.pattern,
                "dependencies": self.dependencies,
            }),
        })


class FieldSpec(RegistryModel):
    """Описание выходного поля парсера или исследования (общая для ядра и LLM)."""

    name: str = Field(min_length=1, description="Имя поля в выходной записи")
    source: str = Field(
        min_length=1,
        description="Capture reference: '$raw', '$raw.<capture>' or '$.<capture>'.",
    )
    required: bool = Field(default=True, description="Обязательность поля")
    category: TypingLiteral["static", "dynamic"] = Field(default="dynamic", description="Статическое (константа) или динамическое (из regex)")
    type: TypingLiteral["string", "integer", "ip", "hex", "timestamp", "boolean", "json"] = Field(default="string", description="Тип значения")
    description: str = Field(default="", description="Описание поля")
    value: str | None = Field(default=None, description="Фиксированное значение (для category='static')")
    allowed_when: dict[str, list[str]] = Field(default_factory=dict, description="Условия дозволенности: поле → значения")
    required_when: dict[str, list[str]] = Field(default_factory=dict, description="Условия обязательности: поле → значения")


class SourceRef(RegistryModel):
    """Ссылка на выход другого слоя: имя слоя + JSON Pointer."""

    layer: str = Field(min_length=1, description="Имя слоя-источника")
    path: str = Field(default="", description="JSON Pointer внутри выхода (пусто = весь выход)")

    @model_validator(mode="after")
    def check_path(self):
        if self.path and not self.path.startswith("/"):
            raise ValueError("source path must be empty or JSON Pointer")
        return self


class LayerBase(RegistryModel):
    """Базовые поля слоя (абстрактная база для PatternLayer/CodecLayer)."""

    id: str = Field(pattern=r"[a-z][a-z0-9_]*$", description="Уникальный идентификатор слоя в парсере")
    source: str | SourceRef = Field(default="$raw", description="Источник: '$raw' (корень) или ссылка на другой слой")
    mode: TypingLiteral["fullmatch", "probe"] = Field(default="fullmatch", description="Режим: полное совпадение или probe-разведка")


class PatternLayer(LayerBase):
    """Слой, применяющий composite-кирпичик к строке."""

    kind: TypingLiteral["pattern"] = Field(default="pattern", description="Дискриминатор (фиксирован)")
    composite: str = Field(min_length=1, description="Имя composite-кирпичика")
    codec: None = Field(default=None, description="Отсутствует (дискриминатор)")


class CodecLayer(LayerBase):
    """Слой, разбирающий формат-контейнер (CEF/CSV/KV/JSON)."""

    kind: TypingLiteral["codec"] = Field(default="codec", description="Дискриминатор (фиксирован)")
    codec: TypingLiteral["cef", "csv", "kv", "json"] = Field(description="Формат контейнера")
    composite: None = Field(default=None, description="Отсутствует (дискриминатор)")
    params: dict = Field(default_factory=dict, description="Параметры кодека (закрытый набор для каждого формата, сверяет pipeline)")

    @model_validator(mode="after")
    def check_probe(self):
        if self.mode == "probe" and self.codec != "json":
            raise ValueError("probe codec currently supports only json")
        return self


Layer = Annotated[PatternLayer | CodecLayer, Field(discriminator="kind")]


def make_layer(**data) -> Layer:
    """Собрать нужный вариант Layer по наличию codec."""
    if data.get("kind") == "codec" or "codec" in data:
        return CodecLayer(**data)
    return PatternLayer(**data)


class EvidenceCase(RegistryModel):
    """Один тестовый кейс парсера: raw-строка + ожидаемые поля."""

    raw: str = Field(min_length=1, description="Исходная строка")
    expected: dict[str, object] = Field(
        default_factory=dict,
        description=(
            "Ожидаемые поля и значения (сверяются движком; покрытие required_fields проверяет validate); "
            "пустой dict означает «вывести»: сборка дописывает значения прогоном парсера по raw"
        ),
    )


class CaptureCondition(RegistryModel):
    """Условие applicability: при каких значениях поля парсер применим."""

    field: str = Field(min_length=1, description="Имя поля")
    equals: str | None = Field(default=None, description="Поле равно этому значению")
    one_of: list[str] | None = Field(default=None, description="Поле входит в этот набор")
    present: bool | None = Field(default=None, description="Поле присутствует/отсутствует")

    @model_validator(mode="after")
    def check_condition(self):
        if self.equals is None and self.one_of is None and self.present is None:
            raise ValueError("capture condition requires equals, one_of or present")
        return self


class ParserDefinition(RegistryModel):
    """Полное определение парсера: слои, условия, поля, примеры."""

    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Идентификатор парсера (семейство.ветка)")
    family: str = Field(min_length=1, description="Семья парсеров")
    layers: list[Layer] = Field(default_factory=list, description="Цепочка слоёв (дискриминируемый union)")
    applicability: list[CaptureCondition] = Field(default_factory=list, description="Условия применимости")
    required_fields: list[str] = Field(min_length=1, description="Обязательные поля выхода")
    record_schema: list[FieldSpec] = Field(default_factory=list, description="Схема записи")
    evidence: list[EvidenceCase] = Field(min_length=1, description="Позитивные примеры")
    negative_evidence: list[str] = Field(min_length=1, description="Негативные примеры (строки, которые НЕ должны парситься)")
    description: str = Field(default="", description="Описание")

    @model_validator(mode="after")
    def check_parser(self):
        if not self.parser_id.startswith(self.family):
            raise ValueError(f"parser_id_family_mismatch:{self.parser_id}:family={self.family}")
        if not self.layers:
            raise ValueError("parser requires layers")
        if self.layers:
            identifiers = [layer.id for layer in self.layers]
            if len(set(identifiers)) != len(identifiers):
                raise ValueError("layer ids must be unique")
            roots = [layer for layer in self.layers if layer.source == "$raw"]
            if len(roots) != 1:
                raise ValueError("parser layers require exactly one $raw root")
            known = set(identifiers)
            for layer in self.layers:
                if isinstance(layer.source, str) and layer.source != "$raw":
                    raise ValueError(f"invalid_layer_source:{layer.source}")
                if isinstance(layer.source, SourceRef) and layer.source.layer not in known:
                    raise ValueError(f"unknown_source_layer:{layer.source.layer}")
            visiting = set()
            visited = set()
            by_id = {layer.id: layer for layer in self.layers}

            def visit(identifier: str):
                if identifier in visited:
                    return
                if identifier in visiting:
                    raise ValueError(f"layer_dependency_cycle:{identifier}")
                visiting.add(identifier)
                source = by_id[identifier].source
                if isinstance(source, SourceRef):
                    visit(source.layer)
                visiting.remove(identifier)
                visited.add(identifier)

            for identifier in identifiers:
                visit(identifier)
        if len(set(self.required_fields)) != len(self.required_fields):
            raise ValueError("required_fields must be unique")
        return self


class RegistrySnapshot(RegistryModel):
    """Версионированный снимок всего реестра."""

    version: int = Field(default=0, ge=0, description="Номер версии")
    family_descriptions: dict[str, str] = Field(default_factory=dict, description="Описания семейств парсеров")
    literals: list[Literal] = Field(default_factory=list, description="Все литералы реестра")
    atoms: list[Atom] = Field(default_factory=list, description="Все атомы реестра")
    composites: list[Composite] = Field(default_factory=list, description="Все композиты реестра")
    parsers: list[ParserDefinition] = Field(default_factory=list, description="Все парсеры реестра")

    @model_validator(mode="after")
    def check_registry(self):
        # Имена кирпичиков — одно пространство имён (ссылки %{NAME}), дубли делают
        # резолв недетерминированным; parser_id — ключ кэша dispatch и идентичность.
        names = [item.name for item in (*self.literals, *self.atoms, *self.composites)]
        duplicated = sorted({name for name in names if names.count(name) > 1})
        if duplicated:
            raise ValueError(f"duplicate_component_name:{duplicated[0]}")
        identifiers = [parser.parser_id for parser in self.parsers]
        duplicated_ids = sorted({item for item in identifiers if identifiers.count(item) > 1})
        if duplicated_ids:
            raise ValueError(f"duplicate_parser_id:{duplicated_ids[0]}")
        return self

    def content_hash(self) -> str:
        return canonical_hash({
            "family_descriptions": self.family_descriptions,
            "literals": [item.model_dump(mode="json") for item in self.literals],
            "atoms": [item.model_dump(mode="json") for item in self.atoms],
            "composites": [item.model_dump(mode="json") for item in self.composites],
            "parsers": [item.model_dump(mode="json") for item in self.parsers],
        })
