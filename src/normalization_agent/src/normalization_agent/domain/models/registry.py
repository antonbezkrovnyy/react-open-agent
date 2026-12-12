"""Кирпичи Normalization Registry: кирпичная идентичность (id/identified), mapping-контракт, snapshot."""
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import NAME, PARSER_ID, RegistryModel, canonical_hash


FieldType = Literal["string", "integer", "number", "boolean", "ip", "timestamp", "json"]
SourceKind = Literal["capture", "constant", "lookup", "computed", "parser"]
PARSER_METADATA_SOURCES = frozenset({"parser_id", "family", "parser_release"})
UnknownPolicy = Literal["error", "unknown", "passthrough"]
ConflictPolicy = Literal["error", "require_equal", "first_wins", "last_wins"]


class SemanticValue(RegistryModel):
    """Одно каноническое значение ValueSet с bilingual-описанием смысла."""

    value: object = Field(description="Каноническое значение (строка, число, флаг)")
    description: str = Field(min_length=1, description="Русское описание смысла значения для пользователя")
    description_en: str = Field(default="", description="Английский исходник описания (до перевода Dream)")


class ValueSet(RegistryModel):
    """Конечный словарь канонических значений с доказательствами эквивалентности."""

    name: str = Field(pattern=NAME.pattern, description="Имя словаря (snake_case, уникально в реестре)")
    description: str = Field(min_length=1, description="Русское описание, когда применять словарь")
    description_en: str = Field(default="", description="Английский исходник описания (до перевода Dream)")
    values: list[SemanticValue] = Field(min_length=1, description="Канонические значения, уникальные по сериализации")
    id: str = Field(default="", description="Content-hash; заполняется через identified()")

    @model_validator(mode="after")
    def check_values(self):
        serialized = [repr(item.value) for item in self.values]
        if len(set(serialized)) != len(serialized):
            raise ValueError("semantic values must be unique")
        return self

    def identified(self) -> "ValueSet":
        return self.model_copy(update={
            "id": canonical_hash({"name": self.name, "values": [item.value for item in self.values]}),
        })


class FieldDefinition(RegistryModel):
    """Нормализованное поле выходного контракта: имя, тип, описание, примеры, опциональный ValueSet."""

    name: str = Field(pattern=NAME.pattern, description="Имя поля в normalized (snake_case, уникально в реестре)")
    description: str = Field(min_length=1, description="Русское описание смысла поля")
    description_en: str = Field(default="", description="Английский исходник описания (до перевода Dream)")
    type: FieldType = Field(description="Тип значения normalized-поля")
    examples: list[object] = Field(default_factory=list, description="Примеры канонических значений")
    aliases: list[str] = Field(default_factory=list, description="Синонимы для поиска reuse; имя не может быть своим alias")
    value_set: str | None = Field(default=None, description="Имя ValueSet с допустимыми значениями или None")
    id: str = Field(default="", description="Content-hash; заполняется через identified()")

    @model_validator(mode="after")
    def check_aliases(self):
        if not self.description.strip():
            raise ValueError("field description must not be blank")
        if len(set(self.aliases)) != len(self.aliases):
            raise ValueError("field aliases must be unique")
        if self.name in self.aliases:
            raise ValueError("field name cannot be its own alias")
        return self

    def identified(self) -> "FieldDefinition":
        return self.model_copy(update={
            "id": canonical_hash({"name": self.name, "type": self.type, "value_set": self.value_set}),
        })


class LookupDefinition(RegistryModel):
    """Конечный mapping наблюдаемого значения в каноническое с политикой неизвестных значений."""

    name: str = Field(pattern=NAME.pattern, description="Имя lookup (snake_case, уникально в реестре)")
    description: str = Field(min_length=1, description="Русское описание, что отображает и откуда словарь")
    description_en: str = Field(default="", description="Английский исходник описания (до перевода Dream)")
    entries: dict[str, object] = Field(min_length=1, description="Наблюдаемое значение -> каноническое значение")
    on_unknown: UnknownPolicy = Field(description="Поведение при неизвестном входе: error|unknown|passthrough")
    id: str = Field(default="", description="Content-hash; заполняется через identified()")

    def identified(self) -> "LookupDefinition":
        return self.model_copy(update={
            "id": canonical_hash({"name": self.name, "entries": self.entries, "on_unknown": self.on_unknown}),
        })


class NormalizationContext(RegistryModel):
    """Контекст наблюдения строки: опорное время, timezone, политика переноса года."""

    reference_time: datetime | None = Field(default=None, description="Опорный момент наблюдения с offset; якорь для timestamp")
    timezone: str | None = Field(default=None, description="IANA-имя timezone источника (например, Europe/Moscow)")
    timestamp_rollover: Literal["past", "future", "nearest"] = Field(
        default="past", description="Как разрешать год без явного указания: past|future|nearest")
    metadata: dict[str, object] = Field(default_factory=dict, description="Дополнительные доказательства контекста (source, device, facility)")


class TransformExample(RegistryModel):
    """Позитивный golden transform: вход -> ожидаемый выход при контексте."""

    input: object = Field(description="Входное значение transform (или object для multi-source)")
    expected: object = Field(description="Ожидаемый канонический выход")
    context: NormalizationContext = Field(default_factory=NormalizationContext, description="Контекст наблюдения для примера")


class TransformNegativeExample(RegistryModel):
    """Негативный golden transform: вход обязан падать с указанным кодом."""

    input: object = Field(description="Входное значение, которое transform обязан отвергнуть")
    error: str = Field(min_length=1, description="Ожидаемый код ошибки отказа")
    context: NormalizationContext = Field(default_factory=NormalizationContext, description="Контекст наблюдения для примера")


class TransformDefinition(RegistryModel):
    """Зарегистрированная детерминированная операция над captures с golden-примерами; implementation уже существует в реестре."""

    name: str = Field(pattern=NAME.pattern, description="Имя transform (snake_case, уникально в реестре)")
    description: str = Field(min_length=1, description="Русское описание преобразования")
    description_en: str = Field(default="", description="Английский исходник описания (до перевода Dream)")
    input_type: FieldType = Field(description="Тип входного значения")
    output_type: FieldType = Field(description="Тип выходного значения; json обязателен при output_fields")
    output_fields: dict[str, FieldType] = Field(
        default_factory=dict, description="Схема полей выхода для output_type=json")
    implementation: str = Field(min_length=1, description="Имя зарегистрированной реализации (код не выдумывается моделью)")
    positive_examples: list[TransformExample] = Field(min_length=1, description="Golden-примеры успеха")
    negative_examples: list[TransformNegativeExample] = Field(min_length=1, description="Golden-примеры отказа")

    id: str = Field(default="", description="Content-hash; заполняется через identified()")

    @model_validator(mode="after")
    def check_output(self):
        if self.output_fields and self.output_type != "json":
            raise ValueError("output_fields require output_type=json")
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


class NormalizationCondition(RegistryModel):
    """Условие применимости MappingRule над capture JSON Pointer."""

    source: str = Field(min_length=1, description="Capture JSON Pointer ($.path или $), на котором проверяется условие")
    equals: object = Field(default=None, description="Требуемое точное значение или None")
    one_of: list[object] | None = Field(default=None, description="Допустимые значения или None")
    present: bool | None = Field(default=None, description="Требование присутствия/отсутствия значения или None")

    @model_validator(mode="after")
    def check_condition(self):
        if not self.source.startswith("$.") and self.source != "$":
            raise ValueError("normalization condition source must be capture JSON Pointer")
        if self.equals is None and self.one_of is None and self.present is None:
            raise ValueError("normalization condition requires equals, one_of or present")
        return self


class MappingRule(RegistryModel):
    """Правило mapping capture -> normalized-поле: constant/capture/lookup/computed/parser без доступа к RAW."""

    name: str = Field(pattern=NAME.pattern, description="Имя правила, уникально внутри профиля")
    field: str = Field(pattern=NAME.pattern, description="Целевое FieldDefinition.name")
    kind: SourceKind = Field(description="Вид источника: capture|constant|lookup|computed|parser")
    source: object = Field(description="Capture JSON Pointer, константа или parser metadata; null при sources для multi-source computed")
    sources: dict[str, str] | None = Field(
        default=None, description="logical_name -> capture JSON Pointer для multi-source computed (только при kind=computed)")
    lookup: str | None = Field(default=None, description="Имя LookupDefinition (только при kind=lookup)")
    transform: str | None = Field(default=None, description="Имя TransformDefinition (только при kind=computed)")
    output: str | None = Field(default=None, description="Поле json-выхода transform для kind=computed")
    conditions: list[NormalizationCondition] = Field(default_factory=list, description="Условия применимости (И-семантика)")
    priority: int = Field(default=0, description="Порядок разрешения конфликтов: больше = раньше")
    required: bool = Field(default=True, description="Обязательно ли поле при правиле; пропуск даёт ошибку, а не отсутствие значения")

    @model_validator(mode="after")
    def check_rule(self):
        if self.kind == "constant":
            if self.lookup is not None or self.transform is not None or self.output is not None or self.sources is not None:
                raise ValueError("constant rule cannot reference lookup, transform or sources")
            return self
        if self.sources is not None:
            if self.kind != "computed":
                raise ValueError("sources require kind=computed")
            if self.source is not None:
                raise ValueError("computed rule cannot combine source and sources")
            if not self.sources or any(not source.startswith("$.") or len(source) == 2 for source in self.sources.values()):
                raise ValueError("computed sources must be nonempty capture JSON Pointers")
            if self.transform is None:
                raise ValueError("computed rule requires transform reference")
            if self.lookup is not None:
                raise ValueError("lookup reference requires kind=lookup")
            return self
        if not isinstance(self.source, str) or not self.source:
            raise ValueError(f"{self.kind} rule requires a nonempty string source")
        if self.kind == "parser" and self.source not in PARSER_METADATA_SOURCES:
            allowed = ", ".join(sorted(PARSER_METADATA_SOURCES))
            raise ValueError(f"parser metadata source must be one of: {allowed}")
        if self.kind == "lookup" and self.lookup is None:
            raise ValueError("lookup rule requires lookup reference")
        if self.kind == "computed" and self.transform is None:
            raise ValueError("computed rule requires transform reference")
        if self.kind != "lookup" and self.lookup is not None:
            raise ValueError("lookup reference requires kind=lookup")
        if self.kind != "computed" and (self.transform is not None or self.output is not None):
            raise ValueError("transform and output require kind=computed")
        if self.kind in {"capture", "lookup"} and not self.source.startswith("$.") and self.source != "$":
            raise ValueError("capture and lookup sources must be JSON Pointer")
        if self.kind == "computed" and not self.source.startswith("$.") and self.source != "$":
            raise ValueError("computed source must be capture JSON Pointer; raw access is forbidden")
        return self


class NormalizationInput(RegistryModel):
    """Абстрактный вход NormalizationComponent: logical_name + тип, не capture профиля."""

    name: str = Field(pattern=NAME.pattern, description="Logical name входа компонента")
    description: str = Field(min_length=1, description="Русское описание входа")
    description_en: str = Field(default="", description="Английский исходник описания (до перевода Dream)")
    type: FieldType = Field(description="Ожидаемый тип входа")


class NormalizationComponent(RegistryModel):
    """Переиспользуемая группа MappingRule с абстрактными inputs; идентичность — content-hash состава."""

    name: str = Field(pattern=NAME.pattern, description="Имя компонента (snake_case, уникально в реестре)")
    description: str = Field(min_length=1, description="Русское описание составной группы правил")
    description_en: str = Field(default="", description="Английский исходник описания (до перевода Dream)")
    inputs: list[NormalizationInput] = Field(default_factory=list, description="Абстрактные входы; source'ы правил ссылаются только на них")
    rules: list[MappingRule] = Field(min_length=1, description="Составные правила с именами unique внутри компонента")
    component_hash: str = Field(default="", description="content_hash() состава; заполняется через identified()")

    @model_validator(mode="after")
    def check_component(self):
        input_names = [item.name for item in self.inputs]
        if len(set(input_names)) != len(input_names):
            raise ValueError("normalization component input names must be unique")
        rule_names = [item.name for item in self.rules]
        if len(set(rule_names)) != len(rule_names):
            raise ValueError("normalization component rule names must be unique")
        known = set(input_names)
        for rule in self.rules:
            sources = [condition.source for condition in rule.conditions]
            if rule.kind in {"capture", "lookup", "computed"} and isinstance(rule.source, str):
                sources.append(rule.source)
            if rule.sources:
                sources.extend(rule.sources.values())
            for source in sources:
                input_name = source[2:].split("/", 1)[0] if source.startswith("$.") else ""
                if input_name not in known:
                    raise ValueError(f"component source must reference declared input: {source}")
        return self

    def identified(self) -> "NormalizationComponent":
        return self.model_copy(update={"component_hash": self.content_hash()})

    def content_hash(self) -> str:
        return canonical_hash({
            "name": self.name,
            "inputs": [{"name": item.name, "type": item.type} for item in self.inputs],
            "rules": [item.model_dump(mode="json") for item in self.rules],
        })


class ComponentBinding(RegistryModel):
    """Привязка компонента к профилю: logical_name входа -> capture JSON Pointer профиля."""

    name: str = Field(pattern=NAME.pattern, description="Имя экземпляра связки внутри профиля")
    component: str = Field(pattern=NAME.pattern, description="Имя NormalizationComponent")
    component_hash: str = Field(default="", description="Ожидаемый component_hash компонента; пустой — любой")
    inputs: dict[str, str] = Field(default_factory=dict, description="logical_name входа -> capture JSON Pointer профиля")

    @model_validator(mode="after")
    def check_bindings(self):
        for source in self.inputs.values():
            if not source.startswith("$.") or len(source) == 2:
                raise ValueError("component bindings must use capture JSON Pointer")
        return self


class BoundMappingRule(MappingRule):
    """Правило, развёрнутое из компонента: несёт происхождение (component/instance) для lineage."""

    component: str = Field(description="Имя компонента-источника правила")
    component_instance: str = Field(description="Имя ComponentBinding-экземпляра в профиле")


class NormalizationEvidence(RegistryModel):
    """Позитивное доказательство профиля: raw строка с ожидаемым normalized-результатом."""

    raw: str = Field(min_length=1, description="Наблюдаемая строка (вход парсера)")
    context: NormalizationContext = Field(default_factory=NormalizationContext, description="Контекст наблюдения строки")
    expected: dict[str, object] = Field(default_factory=dict, description="Ожидаемые normalized-поля после применения профиля")
    lineage_required: bool = Field(default=True, description="Требовать ли lineage для каждого ожидаемого поля")
    exact: bool = Field(default=True, description="Сравнивать весь normalized или только перечисленные expected")


class NormalizationDefinition(RegistryModel):
    """Профиль нормализации ровно одного parser_id: правила, связки компонентов, контракт полей, Evidence."""

    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Scoped parser_id; профиль применим только к нему")
    parser_release: int = Field(ge=0, description="Версия parser release, под которой собран профиль")
    parser_schema_version: str = Field(default="", description="Схема captures парсера на момент сборки профиля")
    rules: list[MappingRule] = Field(default_factory=list, description="Прямые MappingRule профиля")
    components: list[ComponentBinding] = Field(default_factory=list, description="Связки переиспользуемых компонентов")
    required_fields: list[str] = Field(default_factory=list, description="Поля, обязательные в каждом normalized")
    allowed_fields: list[str] = Field(default_factory=list, description="Закрытый контракт выхода: пустой — разрешены все известные поля")
    conflict_policy: ConflictPolicy = Field(default="error", description="Разрешение конфликтов источников: error|require_equal|first_wins|last_wins")
    evidence: list[NormalizationEvidence] = Field(min_length=1, description="Позитивные доказательства (>=1)")
    negative_evidence: list[str] = Field(default_factory=list, description="Raw-строки, обязанные отвергаться профилем")

    @model_validator(mode="after")
    def check_profile(self):
        if not self.rules and not self.components:
            raise ValueError("normalization profile requires rules or components")
        binding_names = [binding.name for binding in self.components]
        if len(set(binding_names)) != len(binding_names):
            raise ValueError("component binding names must be unique")
        names = [rule.name for rule in self.rules]
        if len(set(names)) != len(names):
            raise ValueError("mapping rule names must be unique")
        if len(set(self.required_fields)) != len(self.required_fields):
            raise ValueError("required fields must be unique")
        if len(set(self.allowed_fields)) != len(self.allowed_fields):
            raise ValueError("allowed fields must be unique")
        return self


class NormalizationSnapshot(RegistryModel):
    """Снимок Normalization Registry: все кирпичи реестра нормализации одной версии."""

    version: int = Field(default=0, ge=0, description="Monotonic-версия release (0 — рабочая копия)")
    normalization_fields: list[FieldDefinition] = Field(default_factory=list, description="Кирпичи полей normalized")
    value_sets: list[ValueSet] = Field(default_factory=list, description="Кирпичи словарей значений")
    lookups: list[LookupDefinition] = Field(default_factory=list, description="Кирпичи lookup-ов")
    transforms: list[TransformDefinition] = Field(default_factory=list, description="Кирпичи transform-ов")
    normalization_components: list[NormalizationComponent] = Field(default_factory=list, description="Переиспользуемые группы правил")
    normalization_profiles: list[NormalizationDefinition] = Field(default_factory=list, description="Профили, по одному на parser_id")

    def identified(self) -> "NormalizationSnapshot":
        """Пересчитает content-id каждого кирпича (компонент — через component_hash)."""
        return self.model_copy(update={
            "normalization_fields": [item.identified() for item in self.normalization_fields],
            "value_sets": [item.identified() for item in self.value_sets],
            "lookups": [item.identified() for item in self.lookups],
            "transforms": [item.identified() for item in self.transforms],
            "normalization_components": [item.identified() for item in self.normalization_components],
        })

    def content_hash(self) -> str:
        # идентичность = содержимое: порядок внутри коллекций не значим
        def dumps(items, key):
            return sorted((item.model_dump(mode="json") for item in items), key=lambda item: item[key])
        return canonical_hash({
            "normalization_fields": dumps(self.normalization_fields, "name"),
            "value_sets": dumps(self.value_sets, "name"),
            "lookups": dumps(self.lookups, "name"),
            "transforms": dumps(self.transforms, "name"),
            "normalization_components": dumps(self.normalization_components, "name"),
            "normalization_profiles": dumps(self.normalization_profiles, "parser_id"),
        })


class Provenance(RegistryModel):
    """Запись lineage: чем доказано каждое normalized-значение (правило, источник, transform/lookup, Evidence)."""

    field: str = Field(description="Normalized-поле")
    value: object = Field(description="Вычисленное значение")
    source_kind: SourceKind = Field(description="Вид источника значения")
    source_values: dict[str, object] = Field(default_factory=dict, description="Значения источников (logical_name -> значение)")
    rule: str = Field(description="Имя применимого правила")
    transform: str | None = Field(default=None, description="Использованный transform или None")
    lookup: str | None = Field(default=None, description="Использованный lookup или None")
    evidence: list[str] = Field(default_factory=list, description="Доказательства (capture-значения, ссылки на Evidence)")
    context: dict[str, object] = Field(default_factory=dict, description="Части контекста, участвовавшие в вычислении")
    parser_id: str = Field(description="Scoped parser_id источника")
    input_type: str = Field(description="Тип входа правила")
    output_type: str = Field(description="Тип выхода (типа поля)")
    coercion: str = Field(default="coerce_type", description="Метка приведения типа")
    component: str | None = Field(default=None, description="Компонент-источник правила или None")
    component_instance: str | None = Field(default=None, description="Экземпляр связки в профиле или None")


class NormalizationResult(RegistryModel):
    """Результат детерминированной нормализации строки: normalized + lineage + неиспользованные captures."""

    ok: bool = Field(description="Истина, когда errors пуст и контракт профиля выполнен")
    parser_id: str = Field(description="Scoped parser_id, применённый к строке")
    raw: str = Field(description="Наблюдаемая строка дословно")
    context: NormalizationContext = Field(description="Контекст наблюдения")
    captures: dict[str, object] = Field(description="Captures парсера (единственный вход нормализатора)")
    normalized: dict[str, object] = Field(description="Нормализованные поля по контракту профиля")
    lineage: list[Provenance] = Field(description="Запись происхождения каждого normalized-значения")
    unused_captures: dict[str, object] = Field(description="Captures, не использованные ни одним правилом (не ошибка, а факт)")
    errors: list[str] = Field(default_factory=list, description="Коды отказов движка/гейтов")
    parser_trace: list[dict] = Field(default_factory=list, description="Trace парсера как доказательство captures")
