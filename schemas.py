from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SchemaModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StructureLayer(SchemaModel):
    """Один обоснованный слой пути от исходной строки к извлекаемому значению."""

    path: str = Field(description="Уникальный путь к слою или значению, например $.header.timestamp.")
    format: str = Field(description="Наблюдаемый или предполагаемый формат содержимого этого пути.")
    role: Literal["envelope", "payload", "value"] = Field(
        description="Роль: envelope — конверт, payload — вложенные данные, value — конечное значение."
    )
    transform: str | None = Field(
        description="Преобразование, необходимое для перехода к содержимому слоя; null, если его нет."
    )
    confidence: Literal["observed", "inferred", "hypothesis"] = Field(
        description="Степень подтверждения: наблюдение, вывод из наблюдений или проверяемая гипотеза."
    )


class RecordField(SchemaModel):
    """Поле минимального контракта результата детерминированного разбора одной Family."""

    name: str = Field(description="Имя выходного поля; должно совпадать с именем Grok capture или поля pipeline, если извлекается.")
    category: Literal["static", "dynamic"] = Field(
        description="static — стабильная грамматика Family; dynamic — значение конкретного наблюдения."
    )
    type: str = Field(description="Логический тип значения, например string, integer, ipv4 или timestamp.")
    required: bool = Field(
        description="True только если корректный разбор любой допустимой записи Family невозможен без этого поля."
    )
    source: str = Field(
        description="Путь из structure к исходному значению либо явное обозначение контракта Family для static-поля."
    )


class FormatFeature(SchemaModel):
    """Свойство формата и непосредственное следствие этого свойства для разбора."""

    property: str = Field(description="Конкретное свойство формата с пометкой observed, inferred или hypothesis.")
    implication: str = Field(description="Решение или ограничение разбора, которое следует из этого свойства.")


class Pitfall(SchemaModel):
    """Неоднозначность самого формата, механизм ошибки и способ её разрешения."""

    name: str = Field(description="Короткое однозначное название особенности, приводящей к ошибке.")
    mechanism: str = Field(description="Как именно это свойство формата приводит к неверному или неполному разбору.")
    remediation: str = Field(description="Правило разбора или нормализации, устраняющее неоднозначность.")


class GrokPattern(SchemaModel):
    """Именованная человекочитаемая Grok-конструкция без семантического capture по умолчанию."""

    name: str = Field(description="Уникальное имя конструкции из букв, цифр и подчёркиваний, например SYSLOGTIMEWITHYEAR.")
    definition: str = Field(
        description="Regex-тело конструкции; может ссылаться на другие конструкции через %{ИМЯ} или %{ИМЯ:capture}."
    )
    description: str = Field(description="Какой фрагмент формата распознаёт конструкция и каковы границы её применения.")
    positive_examples: list[str] = Field(
        default_factory=list,
        description="Примеры, которые конструкция обязана принять; минимум один для новой конструкции.",
    )
    negative_examples: list[str] = Field(
        default_factory=list,
        description="Примеры, которые конструкция обязана отклонить; минимум один для новой конструкции.",
    )


class GrokLayer(SchemaModel):
    """Один последовательно исполняемый слой Grok-парсера."""

    name: str = Field(description="Уникальное имя слоя для диагностики failed_layer.")
    source: str = Field(
        description="Для первого слоя — raw; для следующего — имя capture, полученного непосредственно предыдущим слоем."
    )
    pattern: str = Field(
        description="Grok-выражение для полного совпадения входа слоя; используй %{ИМЯ:capture} для извлечения полей."
    )


class FieldConstraint(SchemaModel):
    """Ограничение значения или присутствия capture в зависимости от других captures."""

    field: str = Field(description="Имя capture или pipeline-поля, к которому применяется ограничение.")
    equals: str | int | float | bool | None = Field(
        default=None,
        description="Если задано, поле обязано точно равняться значению; используется как детерминированный ключ dispatch.",
    )
    allowed_when: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Если field присутствует, перечисленные captures должны иметь одно из допустимых значений.",
    )
    required_when: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Если перечисленные captures имеют одно из значений, field обязан быть непустым.",
    )
    description: str = Field(description="Смысловое обоснование ограничения и наблюдения, на которых оно основано.")


class PipelineStage(SchemaModel):
    """Одна детерминированная стадия разбора с явным источником входа."""

    name: str = Field(description="Уникальное имя стадии для trace и диагностики failed_layer.")
    codec: Literal["grok", "cef", "csv", "kv"] = Field(description="Модельный Grok либо детерминированный кодек payload.")
    source: str = Field(
        description=(
            "Для первой стадии — raw; для следующей — stages.<имя_предыдущей>.fields.<поле>, "
            "например stages.envelope.fields.message."
        )
    )
    params: dict[str, Any] = Field(
        default_factory=dict,
        description="Для grok — pattern/patterns; для cef — {}; для csv/kv — параметры разделителей и подписей.",
    )


class ParserDefinition(SchemaModel):
    """Grok-слои либо детерминированный pipeline и ограничения одной revision."""

    kind: Literal["grok", "pipeline"] = Field(
        default="grok",
        description="grok — patterns/layers; pipeline — stages. Режимы нельзя смешивать.",
    )
    patterns: list[GrokPattern] = Field(
        default_factory=list,
        description="Пользовательские Grok-конструкции; только для kind=grok.",
    )
    layers: list[GrokLayer] = Field(
        default_factory=list,
        description="Слои Grok-разбора от raw к вложенным данным; только для kind=grok.",
    )
    stages: list[PipelineStage] = Field(
        default_factory=list,
        description="Упорядоченные детерминированные стадии; обязательны и только для kind=pipeline.",
    )
    constraints: list[FieldConstraint] = Field(
        default_factory=list,
        description="Межполевые ограничения, которые невозможно выразить одной конструкцией без ложных комбинаций.",
    )

    @model_validator(mode="after")
    def check_parser_mode(self):
        if self.kind == "grok":
            if self.stages:
                raise ValueError("Для kind=grok stages должны быть пустыми.")
            if not self.layers:
                raise ValueError("Для kind=grok layers не должен быть пустым.")
        else:
            if not self.stages:
                raise ValueError("Для kind=pipeline stages не должны быть пустыми.")
            if self.patterns or self.layers:
                raise ValueError("Для kind=pipeline patterns/layers должны быть пустыми.")
        return self


class ParserReference(SchemaModel):
    """Сохранённая parser revision; runner подставляет её точное содержимое из Registry."""

    family_id: str = Field(min_length=1)
    revision: int = Field(ge=1)


class Response(SchemaModel):
    """Полный результат исследования одной parser Family: смысл, контракт и исполняемый parser."""

    essence: str = Field(description="Кратко: участники события, действие и результат без рекомендаций и догадок.")
    structure: list[StructureLayer] = Field(description="Упорядоченные слои от RAW к значениям без выдуманной вложенности.")
    strategy: list[str] = Field(description="Только проектные решения; без альтернатив, обоснований и рекомендаций.")
    record_schema: list[RecordField] = Field(description="Минимально полный контракт выходных полей одной Family.")
    format_features: list[FormatFeature] = Field(description="Свойства формата и обязательные следствия для разбора.")
    pitfalls: list[Pitfall] = Field(description="Только неоднозначности формата, их механизм и разрешение.")
    parser: ParserDefinition | ParserReference = Field(
        description="Полный candidate либо ссылка family_id+revision после сохранения и execution."
    )


class LogSample(SchemaModel):
    sample_id: str = Field(min_length=1, description="Стабильный идентификатор примера внутри батча.")
    raw: str = Field(description="Полная исходная RAW-строка без изменений.")


class ResearchBatch(SchemaModel):
    cluster_id: int = Field(description="Идентификатор технического кластера предварительной группировки.")
    total_logs_in_cluster: int = Field(ge=1, description="Полное число строк в исходном кластере.")
    samples: list[LogSample] = Field(min_length=1, description="Контрастные RAW-примеры для исследования.")

    @model_validator(mode="after")
    def check_batch(self):
        sample_ids = [sample.sample_id for sample in self.samples]
        if len(set(sample_ids)) != len(sample_ids):
            raise ValueError("sample_id должен быть уникальным внутри ResearchBatch.")
        if self.total_logs_in_cluster < len(self.samples):
            raise ValueError("total_logs_in_cluster не может быть меньше числа samples.")
        return self


class FamilyResearchGroup(SchemaModel):
    sample_ids: list[str] = Field(min_length=1, description="Примеры, описываемые одной parser Family.")
    response: Response = Field(description="Обычный результат исследования одной parser Family.")

    @model_validator(mode="after")
    def check_unique_samples(self):
        if len(set(self.sample_ids)) != len(self.sample_ids):
            raise ValueError("sample_id не должен повторяться внутри FamilyResearchGroup.")
        return self


class ResearchBatchResponse(SchemaModel):
    groups: list[FamilyResearchGroup] = Field(
        default_factory=list,
        description="Одна или несколько независимых parser groups; каждая содержит обычный Response.",
    )
    unresolved_sample_ids: list[str] = Field(
        default_factory=list,
        description="Примеры, для которых недостаточно доказательств надёжного parser.",
    )

    @model_validator(mode="after")
    def check_unresolved_samples(self):
        if len(set(self.unresolved_sample_ids)) != len(self.unresolved_sample_ids):
            raise ValueError("sample_id не должен повторяться в unresolved_sample_ids.")
        return self


class ParserResult(SchemaModel):
    """Результат Grok- или pipeline-разбора, проверяемый на полноту и обязательные поля."""

    ok: bool = Field(description="True только при полном разборе всех слоёв с пустым residual.")
    captures: dict[str, str] = Field(description="Извлечённые строковые значения по именам captures.")
    residual: str = Field(description="Неразобранный остаток; при успехе должен быть пустой строкой.")
    error: str | None = Field(default=None, description="Код ошибки исполнения либо null при успехе.")
    trace: list[dict[str, Any]] = Field(default_factory=list, description="Трассировка отдельных слоёв, если она возвращена.")
    failed_layer: str | None = Field(default=None, description="Имя слоя, на котором разбор остановился.")


class Observation(SchemaModel):
    """Одна исходная строка и опциональные эталонные captures для регрессионной проверки."""

    raw: str = Field(description="Исходная строка целиком, без предварительного изменения или unescaping.")
    expected: dict[str, str | int | float | bool] = Field(
        default_factory=dict,
        description="Ожидаемые capture: значение; сравниваются со строковым представлением фактического capture.",
    )


class ParserBaseline(SchemaModel):
    """Прежняя Grok- или pipeline-ревизия и её наблюдения для независимой регрессии."""

    family_id: str | None = Field(
        default=None,
        description="Сохранённая Family; вместе с revision загружает прежний parser и его контракт из Registry.",
    )
    revision: int | None = Field(
        default=None,
        ge=1,
        description="Сохранённая parser revision для автоматической загрузки baseline.",
    )
    kind: Literal["grok", "pipeline"] = Field(default="grok", description="Тип прежнего parser; должен совпадать с candidate.")
    layers: list[GrokLayer] = Field(default_factory=list, description="Слои прежнего Grok-парсера без изменений.")
    patterns: dict[str, str] = Field(
        default_factory=dict,
        description="Отображение ИМЯ → regex-тело для всех конструкций прежнего Grok-парсера.",
    )
    stages: list[PipelineStage] = Field(default_factory=list, description="Стадии прежнего pipeline без изменений.")
    record_schema: list[RecordField] = Field(
        default_factory=list,
        description="Схема прежнего парсера; пустой список означает использование схемы кандидата.",
    )
    observations: list[Observation] = Field(
        default_factory=list,
        description="Строки regression; при family_id+revision пустой список загружается из сохранённой Evidence.",
    )
    constraints: list[FieldConstraint] = Field(
        default_factory=list,
        description="Межполевые ограничения прежнего parser; пустой список означает отсутствие дополнительных правил.",
    )


class FamilyDescription(SchemaModel):
    """Семантическое описание стабильной Family, общее для её parser revisions."""

    summary: str = Field(description="Кратко: назначение Family и тип разбираемых событий.")
    event_semantics: str = Field(description="Участники, действие и смысл событий без привязки к одному RAW-примеру.")
    envelope_and_payload: str = Field(description="Наблюдённые конверты, вложенность, преобразования и варианты payload.")
    dispatch: str = Field(description="Стабильный ключ диспетчеризации, его значение и источник; если ключа нет — явно указать.")
    applicability: str = Field(description="Положительные границы: какие грамматические варианты принадлежат Family.")
    exclusions: str = Field(description="Отрицательные границы и похожие форматы, которые Family не должна разбирать.")


class ParserDescription(SchemaModel):
    """Техническое и смысловое описание одной parser revision для семантического поиска."""

    summary: str = Field(description="Кратко: что разбирает эта ревизия и чем она отличается от других.")
    input_contract: str = Field(description="Ожидаемый RAW, конверт, кодировка и необходимые преобразования.")
    layering: str = Field(description="Порядок Grok-слоёв или pipeline-стадий, связи источников и использованные конструкции/кодеки.")
    output_contract: str = Field(description="Основные выходные поля, типы, обязательность и политика residual.")
    revision_reason: str = Field(description="Причина создания новой ревизии; для первой — основание создания parser.")
    regression_and_limitations: str = Field(
        description="Evidence, регрессионный результат, отрицательные примеры и известные ограничения."
    )


PatternName = Annotated[
    str,
    Field(min_length=1, description="Точное имя Grok-конструкции, например SYSLOGTIMEWITHYEAR."),
]
PatternDefinition = Annotated[
    str,
    Field(
        min_length=1,
        description="Regex-тело; ссылки на другие конструкции записываются как %{ИМЯ} или %{ИМЯ:capture}.",
    ),
]
PatternMap = Annotated[
    dict[str, str],
    Field(description="Объект ИМЯ → regex-тело; это не список объектов GrokPattern."),
]
RawInput = Annotated[str, Field(description="Исходная строка целиком без изменений.")]
LayersInput = Annotated[
    list[GrokLayer],
    Field(description="Непустой список слоёв; первый source=raw, каждый следующий source — capture предыдущего слоя."),
]
StagesInput = Annotated[
    list[PipelineStage],
    Field(description="Непустой список стадий; первая source=raw, каждая следующая ссылается на поле предыдущей стадии."),
]
RecordSchemaInput = Annotated[
    list[RecordField],
    Field(description="Контракт полей, используемый для проверки required и типов integer/ipv4."),
]
ConstraintsInput = Annotated[
    list[FieldConstraint],
    Field(description="Ограничения equals/allowed_when/required_when; пустой список допустим."),
]
