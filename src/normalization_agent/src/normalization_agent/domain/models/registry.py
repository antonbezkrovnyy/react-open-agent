"""Упрощённые кирпичи Normalization Registry: поля, правила, профили, snapshot."""
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import NAME, PARSER_ID, RegistryModel, canonical_hash


FieldType = Literal["string", "integer", "number", "boolean", "ip", "timestamp", "json"]
SourceKind = Literal["capture", "constant", "lookup", "computed", "parser"]
UnknownPolicy = Literal["error", "unknown", "passthrough"]
ConflictPolicy = Literal["error", "require_equal", "first_wins", "last_wins"]
PARSER_METADATA_SOURCES = frozenset({"parser_id", "family", "parser_release"})


class NormalizationContext(RegistryModel):
    """Контекст наблюдения строки: опорное время, timezone, политика переноса года."""

    reference_time: datetime | None = Field(default=None, description="Опорный момент наблюдения с offset")
    timezone: str | None = Field(default=None, description="IANA-имя timezone источника")
    timestamp_rollover: Literal["past", "future", "nearest"] = Field(
        default="past", description="Как разрешать год без явного указания")
    metadata: dict[str, object] = Field(default_factory=dict, description="Дополнительные доказательства контекста")

    @model_validator(mode="after")
    def check_reference_time(self):
        if self.reference_time is not None and self.reference_time.utcoffset() is None:
            raise ValueError("reference_time must include a timezone offset")
        return self


class FieldDefinition(RegistryModel):
    """Нормализованное поле выходного контракта."""

    name: str = Field(pattern=NAME.pattern, description="Имя поля в normalized (snake_case)")
    description: str = Field(min_length=1, description="Человекочитаемое описание смысла поля")
    description_en: str = Field(default="", description="Английский исходник описания (до перевода Dream)")
    type: FieldType = Field(description="Тип значения normalized-поля")
    examples: list[object] = Field(default_factory=list, description="Примеры канонических значений")
    aliases: list[str] = Field(default_factory=list, description="Синонимы для поиска reuse")
    allowed_values: list[object] | None = Field(default=None, description="Допустимые канонические значения поля")
    id: str = Field(default="", description="Content-hash; заполняется через identified()")

    @model_validator(mode="after")
    def check_field(self):
        if not self.description.strip():
            raise ValueError("field description must not be blank")
        if len(set(self.aliases)) != len(self.aliases):
            raise ValueError("field aliases must be unique")
        if self.name in self.aliases:
            raise ValueError("field name cannot be its own alias")
        if self.allowed_values is not None and len(self.allowed_values) != len(set(map(repr, self.allowed_values))):
            raise ValueError("allowed_values must be unique")
        return self

    def identified(self) -> "FieldDefinition":
        return self.model_copy(update={
            "id": canonical_hash({
                "name": self.name,
                "type": self.type,
                "allowed_values": self.allowed_values,
            }),
        })


class LookupDefinition(RegistryModel):
    """Конечный mapping наблюдаемого значения в каноническое."""

    name: str = Field(pattern=NAME.pattern, description="Имя lookup (snake_case)")
    description: str = Field(min_length=1, description="Что отображает и откуда словарь")
    description_en: str = Field(default="", description="Английский исходник описания")
    entries: dict[str, object] = Field(min_length=1, description="Наблюдаемое значение -> каноническое")
    on_unknown: UnknownPolicy = Field(default="error", description="Поведение при неизвестном входе")
    id: str = Field(default="", description="Content-hash")

    def identified(self) -> "LookupDefinition":
        return self.model_copy(update={
            "id": canonical_hash({"name": self.name, "entries": self.entries, "on_unknown": self.on_unknown}),
        })


class TransformExample(RegistryModel):
    """Позитивный golden transform: вход -> ожидаемый выход."""

    input: object = Field(description="Входное значение (или object для multi-source)")
    expected: object = Field(description="Ожидаемый канонический выход")
    context: NormalizationContext = Field(default_factory=NormalizationContext, description="Контекст наблюдения для примера")


class TransformNegativeExample(RegistryModel):
    """Негативный golden transform: вход обязан падать с указанным кодом."""

    input: object = Field(description="Входное значение, которое transform обязан отвергнуть")
    error: str = Field(min_length=1, description="Ожидаемый код ошибки")
    context: NormalizationContext = Field(default_factory=NormalizationContext, description="Контекст наблюдения для негативного примера")


class TransformDefinition(RegistryModel):
    """Зарегистрированная детерминированная операция над captures."""

    name: str = Field(pattern=NAME.pattern, description="Имя transform (snake_case)")
    description: str = Field(min_length=1, description="Описание преобразования")
    description_en: str = Field(default="", description="Английский исходник описания")
    input_type: FieldType = Field(description="Тип входного значения")
    output_type: FieldType = Field(description="Тип выходного значения")
    output_fields: dict[str, FieldType] = Field(default_factory=dict, description="Схема json-выхода")
    implementation: str = Field(min_length=1, description="Имя зарегистрированной реализации")
    positive_examples: list[TransformExample] = Field(default_factory=list, description="Golden-примеры успеха")
    negative_examples: list[TransformNegativeExample] = Field(default_factory=list, description="Golden-примеры отказа")
    id: str = Field(default="", description="Content-hash")

    @model_validator(mode="after")
    def check_output(self):
        if self.output_fields and self.output_type != "json":
            raise ValueError("output_fields require output_type=json")
        if not self.positive_examples:
            raise ValueError("transform requires at least one positive golden example")
        if not self.negative_examples:
            raise ValueError("transform requires at least one negative golden example")
        return self

    def identified(self) -> "TransformDefinition":
        return self.model_copy(update={
            "id": canonical_hash({
                "name": self.name,
                "implementation": self.implementation,
                "input_type": self.input_type,
                "output_type": self.output_type,
                "output_fields": self.output_fields,
            }),
        })


class Condition(RegistryModel):
    """Условие применимости Rule над capture JSON Pointer."""

    field: str = Field(min_length=1, description="Capture JSON Pointer ($.path)")
    equals: object = Field(default=None, description="Требуемое точное значение")
    one_of: list[object] | None = Field(default=None, description="Допустимые значения")
    present: bool | None = Field(default=None, description="Требование присутствия/отсутствия")

    @model_validator(mode="after")
    def check_condition(self):
        if not self.field.startswith("$.") and self.field != "$":
            raise ValueError("condition field must be capture JSON Pointer")
        if self.equals is None and self.one_of is None and self.present is None:
            raise ValueError("condition requires equals, one_of or present")
        return self


class Rule(RegistryModel):
    """Правило mapping capture -> normalized-поле через expression source."""

    name: str = Field(pattern=NAME.pattern, description="Имя правила, уникально внутри профиля/компонента")
    field: str = Field(pattern=NAME.pattern, description="Целевое FieldDefinition.name")
    source: str = Field(min_length=1, description="Expression: capture:$.x | const:x | lookup:name:$.x | transform:name:$.x | meta:family")
    sources: dict[str, str] | None = Field(default=None, description="logical_name -> capture JSON Pointer для multi-source computed")
    required: bool = Field(default=True, description="Обязательно ли поле при правиле")
    conditions: list[Condition] = Field(default_factory=list, description="Условия применимости (И-семантика)")
    priority: int = Field(default=0, description="Порядок разрешения конфликтов")
    component: str | None = Field(default=None, description="Компонент-источник правила")
    component_instance: str | None = Field(default=None, description="Экземпляр связки компонента")

    @model_validator(mode="after")
    def check_rule(self):
        parts = self.source.split(":")
        kind = parts[0]
        if kind not in {"capture", "const", "lookup", "transform", "meta"}:
            raise ValueError(f"rule source kind must be capture|const|lookup|transform|meta, got {kind}")
        if self.sources is not None and kind != "transform":
            raise ValueError("sources require transform source kind")
        if kind == "meta":
            if len(parts) != 2 or parts[1] not in PARSER_METADATA_SOURCES:
                allowed = ", ".join(sorted(PARSER_METADATA_SOURCES))
                raise ValueError(f"parser metadata source must be one of: {allowed}")
        elif kind == "capture":
            if len(parts) != 2:
                raise ValueError("capture source must be capture:$.path")
        elif kind in {"lookup", "transform"}:
            if len(parts) != 3 or not parts[1]:
                raise ValueError(f"{kind} source must be {kind}:name:$.path")
        elif kind == "const" and len(parts) < 2:
            raise ValueError("const source requires a value")
        if kind in {"capture", "lookup", "transform"}:
            path = parts[-1]
            if path == "$raw":
                raise ValueError("raw access is forbidden: source must be a capture JSON Pointer")
            if not path.startswith("$.") and path != "$":
                raise ValueError(f"{kind} source path must be capture JSON Pointer")
        if self.sources is not None:
            for source in self.sources.values():
                if source == "$raw":
                    raise ValueError("raw access is forbidden: sources must be capture JSON Pointers")
                if not source.startswith("$.") or len(source) == 2:
                    raise ValueError("computed sources must be nonempty capture JSON Pointers")
        return self

    @property
    def kind(self) -> SourceKind:
        head = self.source.split(":", 1)[0]
        if head == "const":
            return "constant"
        if head == "meta":
            return "parser"
        if head == "transform":
            return "computed"
        return head  # type: ignore[return-value]

    def source_path(self) -> str | None:
        """Возвращает capture JSON Pointer для capture/lookup/computed."""
        if self.kind not in {"capture", "lookup", "computed"}:
            return None
        parts = self.source.split(":")
        return parts[-1]

    def ref_name(self) -> str | None:
        """Возвращает имя lookup/transform для kind=lookup/computed."""
        if self.kind not in {"lookup", "computed"}:
            return None
        parts = self.source.split(":")
        if len(parts) == 3:
            return parts[1]
        return None


class NormalizationComponent(RegistryModel):
    """Переиспользуемая группа Rule с абстрактными inputs."""

    name: str = Field(pattern=NAME.pattern, description="Имя компонента (snake_case)")
    description: str = Field(min_length=1, description="Описание составной группы")
    description_en: str = Field(default="", description="Английский исходник описания")
    inputs: list[str] = Field(default_factory=list, description="Имена абстрактных входов")
    rules: list[Rule] = Field(min_length=1, description="Правила компонента")
    component_hash: str = Field(default="", description="content_hash состава")

    @model_validator(mode="after")
    def check_component(self):
        if len(set(self.inputs)) != len(self.inputs):
            raise ValueError("component input names must be unique")
        names = [rule.name for rule in self.rules]
        if len(set(names)) != len(names):
            raise ValueError("component rule names must be unique")
        known = set(self.inputs)
        for rule in self.rules:
            path = rule.source_path()
            if path is not None:
                input_name = path[2:].split("/", 1)[0]
                if input_name not in known:
                    raise ValueError(f"component source must reference declared input: {path}")
            for source in (rule.sources or {}).values():
                input_name = source[2:].split("/", 1)[0]
                if input_name not in known:
                    raise ValueError(f"component computed source must reference declared input: {source}")
            for condition in rule.conditions:
                input_name = condition.field[2:].split("/", 1)[0]
                if input_name not in known:
                    raise ValueError(f"component condition must reference declared input: {condition.field}")
        return self

    def identified(self) -> "NormalizationComponent":
        return self.model_copy(update={"component_hash": self.content_hash()})

    def content_hash(self) -> str:
        return canonical_hash({
            "name": self.name,
            "inputs": self.inputs,
            "rules": [rule.model_dump(mode="json") for rule in self.rules],
        })


class ComponentBinding(RegistryModel):
    """Привязка компонента к профилю: input -> capture JSON Pointer."""

    name: str = Field(pattern=NAME.pattern, description="Имя экземпляра связки внутри профиля")
    component: str = Field(pattern=NAME.pattern, description="Имя NormalizationComponent")
    component_hash: str = Field(default="", description="Ожидаемый component_hash; пустой — любой")
    inputs: dict[str, str] = Field(default_factory=dict, description="input -> capture JSON Pointer профиля")

    @model_validator(mode="after")
    def check_bindings(self):
        for source in self.inputs.values():
            if not source.startswith("$.") or len(source) == 2:
                raise ValueError("component binding must use capture JSON Pointer")
        return self


class EvidenceCase(RegistryModel):
    """Позитивное доказательство профиля: raw строка с ожидаемым normalized-результатом."""

    raw: str = Field(min_length=1, description="Наблюдаемая строка (вход парсера)")
    expected: dict[str, object] = Field(default_factory=dict, description="Ожидаемые normalized-поля")
    context: NormalizationContext = Field(default_factory=NormalizationContext, description="Контекст наблюдения")
    lineage_required: bool = Field(default=True, description="Требовать ли lineage для каждого expected поля")
    exact: bool = Field(default=True, description="Сравнивать весь normalized или только перечисленные expected")


class NormalizationProfileEdit(RegistryModel):
    """Model-writable profile fields; parser scope and default evidence remain optional assertions."""

    parser_id: str | None = Field(
        default=None,
        pattern=PARSER_ID.pattern,
        description="Optional parser scope assertion; the controller rejects any mismatch before binding",
    )
    parser_release: int | None = Field(
        default=None,
        ge=0,
        description="Optional parser release assertion; the controller rejects any mismatch before binding",
    )
    parser_schema_version: str | None = Field(
        default=None,
        description="Optional parser schema identity assertion; the controller rejects any mismatch before binding",
    )
    mp_formula: str | None = Field(
        default=None,
        description="Optional Normalization-owned XP composition based on the exact Parser formula",
    )
    mp_capture_map: dict[str, str] = Field(
        default_factory=dict,
        description="Map from Normalization capture names to declared MP transport fields",
    )
    rules: list[Rule] = Field(default_factory=list, description="Direct capture-to-normalized mapping rules")
    components: list[ComponentBinding] = Field(default_factory=list, description="Bindings of reusable components")
    required_fields: list[str] = Field(default_factory=list, description="Required normalized output fields")
    allowed_fields: list[str] = Field(default_factory=list, description="Closed normalized output allowlist")
    conflict_policy: ConflictPolicy = Field(default="error", description="Resolution policy for conflicting sources")
    evidence: list[EvidenceCase] | None = Field(
        default=None,
        description="Optional complete positive cases; null derives evidence from the bound observation",
    )
    negative_evidence: list[str] = Field(default_factory=list, description="RAW observations the profile must reject")


class NormalizationDefinition(RegistryModel):
    """Профиль нормализации ровно одного parser_id."""

    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Scoped parser_id")
    parser_release: int = Field(ge=0, description="Версия parser release")
    parser_schema_version: str = Field(default="", description="Схема captures парсера на момент сборки профиля")
    mp_formula: str | None = Field(
        default=None,
        description="Optional Normalization-owned XP composition based on the exact Parser formula",
    )
    mp_capture_map: dict[str, str] = Field(
        default_factory=dict,
        description="Map from Normalization capture names to declared MP transport fields",
    )
    rules: list[Rule] = Field(default_factory=list, description="Прямые Rule профиля")
    components: list[ComponentBinding] = Field(default_factory=list, description="Связки reusable компонентов")
    required_fields: list[str] = Field(default_factory=list, description="Обязательные поля normalized")
    allowed_fields: list[str] = Field(default_factory=list, description="Закрытый контракт выхода")
    conflict_policy: ConflictPolicy = Field(default="error", description="Разрешение конфликтов источников")
    evidence: list[EvidenceCase] = Field(min_length=1, description="Позитивные доказательства")
    negative_evidence: list[str] = Field(default_factory=list, description="Raw-строки, которые профиль обязан отвергнуть")

    @model_validator(mode="after")
    def check_profile(self):
        if not self.rules and not self.components:
            raise ValueError("normalization profile requires rules or components")
        names = [rule.name for rule in self.rules]
        if len(set(names)) != len(names):
            raise ValueError("mapping rule names must be unique")
        binding_names = [binding.name for binding in self.components]
        if len(set(binding_names)) != len(binding_names):
            raise ValueError("component binding names must be unique")
        if len(set(self.required_fields)) != len(self.required_fields):
            raise ValueError("required fields must be unique")
        if len(set(self.allowed_fields)) != len(self.allowed_fields):
            raise ValueError("allowed fields must be unique")
        if self.mp_formula is not None and not self.mp_formula.strip():
            raise ValueError("mp_formula_empty")
        if self.mp_formula is not None and not self.mp_capture_map:
            raise ValueError("mp_capture_map_required")
        if self.mp_capture_map and self.mp_formula is None:
            raise ValueError("mp_formula_required")
        if any(not name.strip() or not transport.strip() for name, transport in self.mp_capture_map.items()):
            raise ValueError("mp_capture_map_invalid")
        if len(set(self.mp_capture_map.values())) != len(self.mp_capture_map):
            raise ValueError("mp_capture_map_invalid")
        return self


class NormalizationDefinitionsEdit(RegistryModel):
    """Typed atomic collections accepted from the model for one bounded registry edit."""

    normalization_fields: list[FieldDefinition] = Field(default_factory=list, description="Normalized field definitions")
    lookups: list[LookupDefinition] = Field(default_factory=list, description="Deterministic value mappings")
    transforms: list[TransformDefinition] = Field(default_factory=list, description="Registered deterministic transforms")
    normalization_components: list[NormalizationComponent] = Field(default_factory=list, description="Reusable rule groups")
    normalization_profiles: list[NormalizationProfileEdit] = Field(
        default_factory=list,
        description="At most one profile edit for the controller-bound parser",
    )


class NormalizationSnapshot(RegistryModel):
    """Снимок Normalization Registry."""

    version: int = Field(default=0, ge=0, description="Monotonic-версия release")
    normalization_fields: list[FieldDefinition] = Field(default_factory=list, description="Кирпичи полей normalized")
    lookups: list[LookupDefinition] = Field(default_factory=list, description="Кирпичи lookup-ов")
    transforms: list[TransformDefinition] = Field(default_factory=list, description="Кирпичи transform-ов")
    normalization_components: list[NormalizationComponent] = Field(default_factory=list, description="Переиспользуемые группы правил")
    normalization_profiles: list[NormalizationDefinition] = Field(default_factory=list, description="Профили по одному на parser_id")

    def identified(self) -> "NormalizationSnapshot":
        return self.model_copy(update={
            "normalization_fields": [item.identified() for item in self.normalization_fields],
            "lookups": [item.identified() for item in self.lookups],
            "transforms": [item.identified() for item in self.transforms],
            "normalization_components": [item.identified() for item in self.normalization_components],
        })

    def content_hash(self) -> str:
        def dumps(items, key):
            return sorted((item.model_dump(mode="json") for item in items), key=lambda item: item[key])
        return canonical_hash({
            "normalization_fields": dumps(self.normalization_fields, "name"),
            "lookups": dumps(self.lookups, "name"),
            "transforms": dumps(self.transforms, "name"),
            "normalization_components": dumps(self.normalization_components, "name"),
            "normalization_profiles": dumps(self.normalization_profiles, "parser_id"),
        })


class Provenance(RegistryModel):
    """Запись lineage: чем доказано каждое normalized-значение."""

    field: str = Field(description="Normalized-поле")
    value: object = Field(description="Вычисленное значение")
    source_kind: SourceKind = Field(description="Вид источника значения")
    source_values: dict[str, object] = Field(default_factory=dict, description="Значения источников")
    rule: str = Field(description="Имя применимого правила")
    transform: str | None = Field(default=None, description="Использованный transform")
    lookup: str | None = Field(default=None, description="Использованный lookup")
    evidence: list[str] = Field(default_factory=list, description="Доказательства")
    context: dict[str, object] = Field(default_factory=dict, description="Части контекста")
    parser_id: str = Field(description="Scoped parser_id источника")
    input_type: str = Field(description="Тип входа правила")
    output_type: str = Field(description="Тип выхода")
    coercion: str = Field(default="coerce_type", description="Метка приведения типа")
    component: str | None = Field(default=None, description="Компонент-источник")
    component_instance: str | None = Field(default=None, description="Экземпляр связки")


class NormalizationResult(RegistryModel):
    """Результат детерминированной нормализации строки."""

    ok: bool = Field(description="Истина, когда errors пуст и контракт профиля выполнен")
    parser_id: str = Field(description="Scoped parser_id")
    raw: str = Field(description="Наблюдаемая строка")
    context: NormalizationContext = Field(description="Контекст наблюдения")
    captures: dict[str, object] = Field(description="Captures парсера")
    normalized: dict[str, object] = Field(description="Нормализованные поля")
    lineage: list[Provenance] = Field(description="Происхождение каждого normalized-значения")
    unused_captures: dict[str, object] = Field(description="Captures, не использованные ни одним правилом")
    errors: list[str] = Field(default_factory=list, description="Коды отказов движка/гейтов")
    parser_trace: list[dict] = Field(default_factory=list, description="Trace парсера")
