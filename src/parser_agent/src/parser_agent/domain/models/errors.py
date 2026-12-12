"""Каталог кодов ошибок — единый доменный источник правды о кодах.

Коды ошибок — публичный контракт: они сериализуются в БД, доходят до LLM как
recoverable-подсказки и пинятся golden-тестами. Каталог утверждает для каждого
кода, что он значит и (для кодов границы LLM) какое минимальное действие его
снимает. Потребители: `scripts/check_error_codes.py` (KNOWN_ERROR_CODES
генерируется отсюда, дрейф каталога и кода невозможен), тул агента `explain`,
recovery-тексты `agent/`.
"""
from pydantic import Field

from .primitives import RegistryModel


class ErrorSpec(RegistryModel):
    """Спецификация одного кода ошибки: смысл и восстановление."""

    code: str = Field(min_length=1, description="Стабильный строковый код (публичный контракт)")
    meaning: str = Field(min_length=1, description="Что код значит простыми словами")
    recovery: str = Field(default="", description="Минимальное следующее действие; обязательно для llm-кодов")
    llm: bool = Field(default=False, description="Код доходит до LLM как recoverable-подсказка")
    dynamic: bool = Field(default=False, description="Код — стабильный префикс с динамическим суффиксом")


def _spec(code: str, meaning: str, recovery: str = "", *, llm: bool = False, dynamic: bool = False) -> ErrorSpec:
    return ErrorSpec(code=code, meaning=meaning, recovery=recovery, llm=llm, dynamic=dynamic)


ERROR_CATALOG: dict[str, ErrorSpec] = {spec.code: spec for spec in [
    # ── доменные валидаторы (registry/research) ──────────────────────────────
    _spec("contract_source_mismatch", "ResearchReport.record_schema.source ссылается на путь, которого нет в structure",
          "Заведи каждый record_schema.source на существующий path из structure", llm=True, dynamic=True),
    _spec("raw must be dynamic and required", "Поле raw в record_schema обязано быть dynamic и required",
          "Сделай FieldSpec raw dynamic и required"),
    _spec("dispatch message id must be required", "Static msg_id/message_id не required — dispatch не сможет выбрать ветку",
          "Сделай message-id поле required или убери его из static"),
    _spec("layer ids must be unique", "В ParserDefinition два слоя с одним id",
          "Переименуй слой — id адресуются через SourceRef"),
    _spec("parser layers require exactly one $raw root", "У parser должен быть ровно один корневой слой со source=$raw",
          "Оставь один слой с source=$raw, остальные вешай через SourceRef"),
    _spec("invalid_layer_source", "source слоя собран в недопустимой форме",
          "source: '$raw' или SourceRef(layer, path)", llm=True),
    _spec("unknown_source_layer", "SourceRef ссылается на несуществующий id слоя",
          "Исправь layer или path в SourceRef", llm=True),
    _spec("layer_dependency_cycle", "Цикл зависимостей между слоями parser",
          "Разорви цикл: слои образуют DAG от $raw", llm=True),
    _spec("required_fields must be unique", "required_fields содержит дубликаты",
          "Убери дубликаты из required_fields"),
    _spec("literal values must be nonempty", "Literal содержит пустое значение",
          "Удали пустые значения из Literal"),
    _spec("literal values must be unique", "Literal содержит дубликаты значений",
          "Убери дубликаты значений"),
    _spec("literal values and negative examples must be disjoint", "Negative example Literal одновременно является его значением",
          "Пример не должен пересекаться с допустимыми значениями"),
    _spec("source path must be empty or JSON Pointer", "path в SourceRef не пустой и не JSON Pointer",
          "path: '' или '/поле/...' по схеме JSON Pointer"),
    _spec("probe codec currently supports only json", "probe-слой с codec, отличным от json",
          "Для probe оставь codec=json"),
    _spec("capture condition requires equals, one_of or present", "CaptureCondition без ненулевого условия",
          "Заполни equals, one_of или present"),
    _spec("unknown response must not reference a parser", "decision=unknown не может содержать parser_id",
          "Для unknown поставь parser_id=null", llm=True),
    _spec("accepted response requires parser_id", "decision≠unknown без parser_id",
          "Укажи стабильный parser_id из active release", llm=True),
    _spec("parser_id_family_mismatch", "family обязан быть префиксом parser_id",
          "Сделай family префиксом parser_id", llm=True),
    _spec("duplicate_component_name", "Два кирпичика с одним именем",
          "Имя кирпичика уникально в реестре", llm=True),
    _spec("duplicate_parser_id", "Два ParserDefinition с одним parser_id",
          "parser_id уникален в реестре", llm=True),
    _spec("dependency_cycle", "Цикл зависимостей кирпичиков при сборке снапшота",
          "Composite не может зависеть от себя через цепочку; разорви цикл", llm=True, dynamic=True),
    _spec("composite_has_no_dependencies", "Composite без единой ссылки %{NAME}",
          "Статическую лексику вынеси в Literal; Composite обязан ссылаться на кирпичики", llm=True, dynamic=True),
    _spec("unknown_dependency", "Ссылка %{NAME} на несуществующий кирпичик",
          "Добавь недостающий кирпичик или исправь ссылку", llm=True, dynamic=True),
    _spec("component_names_must_be_unique", "Имена кирпичиков пересекаются между типами",
          "Имя кирпичика уникально во всём реестре", llm=True),
    # ── форма наблюдения (case) ──────────────────────────────────────────────
    _spec("case_not_found", "Случай наблюдения с этим case_id отсутствует",
          "Наблюдение начинается с case_id в начале задания; не выдумывай идентификатор", llm=True),
    _spec("case_already_submitted", "Форма уже собрана submit-ом и неизменяема",
          "Наблюдение завершено; новое наблюдение — новый case", llm=True),
    _spec("case_form_incomplete", "Форма заполнена не до конца",
          "Заполни перечисленные слоты и повтори submit", llm=True),
    _spec("report_section_without_report", "Секция отчёта при отсутствии самого отчёта",
          "Сначала заполни весь report (set_case с report=...), затем правь отдельные секции", llm=True),
    _spec("submitted case requires response", "Внутренний инвариант: submitted-статус без собранного ответа", ""),
    _spec("response requires submitted status", "Внутренний инвариант: ответ в форме без статуса submitted", ""),
    # ── движок: identity/структура и слои ────────────────────────────────────
    _spec("invalid_identity_or_dependency_pins", "Отпечатки/pins снапшота не совпали с пересобранными",
          "Пересобери draft через save_draft — пины пересчитаются", llm=True),
    _spec("missing_source_path", "SourceRef без обязательного path",
          "Заполни path в SourceRef", llm=True, dynamic=True),
    _spec("invalid_source", "Форма source слоя недопустима (defense-in-depth)",
          "Собери слой через make_layer", llm=True, dynamic=True),
    _spec("missing_source_layer", "SourceRef ссылается на слой, которого нет среди выполненных",
          "SourceRef.layer обязан быть ранее выполненный слой parser", llm=True, dynamic=True),
    _spec("invalid_source_type", "Тип source слоя недопустим (defense-in-depth)",
          "source: '$raw' или SourceRef", llm=True, dynamic=True),
    _spec("uncovered_probe_remainder", "probe-слой не покрыл остаток входа",
          "Расширь probe или добавь слой, поглощающий остаток", llm=True),
    _spec("ambiguous_remainder_consumers", "Несколько слоёв претендуют на один remainder",
          "Оставь одного потребителя remainder", llm=True),
    # ── движок: Tree DSL ─────────────────────────────────────────────────────
    _spec("invalid_tree_dsl:empty_sequence", "Пустая последовательность(?:) в Tree DSL",
          "Убери пустую группу из pattern", llm=True),
    _spec("invalid_tree_dsl:expected_bounded_repetition", "Квантизатор без {m,n} после подчинённой группы",
          "Tree DSL: повтор только {m,n} после группы", llm=True),
    _spec("invalid_tree_dsl:invalid_repetition_range", "Диапазон {m,n} с m>n",
          "Исправь диапазон повторений", llm=True),
    _spec("invalid_tree_dsl:multiple_quantifiers", "Несколько квантизаторов подряд",
          "Один квантизатор на элемент", llm=True),
    _spec("invalid_tree_dsl:only_non_capturing_groups", "Захватывающая группа в Tree DSL запрещена",
          "Группы только (?:...) без захвата", llm=True),
    _spec("invalid_tree_dsl:unclosed_group", "Незакрытая группа в pattern",
          "Закрой группу в pattern", llm=True),
    _spec("composite_mismatch", "Composite не совпал со строкой",
          "Сверь failing_path/trace и измените последний failed component", llm=True),
    # ── движок: CEF/JSON, бюджеты, dispatch ──────────────────────────────────
    _spec("invalid_cef_prefix", "CEF-префикс рассинхронизирован", "Сверь format и extension в codec", llm=True),
    _spec("invalid_extension_key_at", "Ключ extension вне шаблона CEF", "Исправь ключ extension на месте", llm=True, dynamic=True),
    _spec("duplicate_extension_key", "Дубликат ключа extension CEF", "Ключи extension уникальны", llm=True),
    _spec("unterminated_quoted_value", "Незакрытое кавыченное значение CEF", "Закрой кавычку", llm=True),
    _spec("invalid_character_after_quoted_value", "Мусор после закрытой кавычки CEF", "Убери символы после значения", llm=True),
    _spec("reserved_field_collision", "Внешнее поле начинается с зарезервированного '$'",
          "Переименуй поле — '$' префикс служебных полей", llm=True),
    _spec("resource_limit:max_json_depth", "JSON глубже бюджета PARSER_MAX_JSON_DEPTH", "Уменьши вложенность или подними бюджет", llm=True),
    _spec("resource_limit:max_json_fields", "JSON содержит больше полей, чем бюджет", "Сократи документ или подними бюджет", llm=True),
    _spec("resource_limit:max_raw_chars", "RAW длиннее бюджета PARSER_MAX_RAW_CHARS", "RAW длиннее разрешённого; это свойство строки, не parser", llm=True),
    _spec("no_parser_matched", "Ни один parser не разобрал RAW (dispatch unknown)", "Изучи diagnosis и расширь нужную ветку", llm=True),
    _spec("multiple_parsers_matched", "Два parser разобрали RAW (dispatch ambiguous) — applicability пересекаются",
          "Раздели applicability CaptureCondition; первый match не выбирается", llm=True),
    # ── services: feedback / search / semantic / runtime ─────────────────────
    _spec("category_and_summary_required", "feedback(action=report) без category или summary",
          "Передан report с непустыми category и summary", llm=True),
    _spec("feedback_id_and_resolution_required", "feedback(action=resolve) без feedback_id или resolution",
          "Передай feedback_id и resolution", llm=True),
    _spec("compaction_equivalence_failed", "Компакция изменила поведение на evidence — не сохранена", ""),
    _spec("embedding_provider_batch_size_mismatch", "Embedding-провайдер вернул не то число векторов", ""),
    _spec("embedding_provider_returned_zero_vector", "Embedding-провайдер вернул нулевой вектор", ""),
    _spec("empty_query", "web_search с пустым запросом", "Передай непустой query", llm=True),
    _spec("unsafe_query", "Запрос похож на RAW/IP/многострочник — в web search такое не уходит",
          "Отправь только короткие обезличенные идентификаторы формата", llm=True),
    _spec("invalid_limit", "limit вне диапазона 1..10", "limit от 1 до 10", llm=True),
    _spec("searxng_unavailable", "SearXNG недоступен", "Зафиксируй uncertainty вместо выдуманной атрибуции", llm=True),
    # ── storage: guard-коды репозиториев ─────────────────────────────────────
    _spec("feedback_agent_must_be_parser_or_normalization", "agent feedback вне закрытого набора", ""),
    _spec("feedback_target_agent_must_be_parser_or_normalization", "target_agent вне закрытого набора", ""),
    _spec("research_not_found", "Исследование с этим id отсутствует", ""),
    _spec("english_description_empty", "Английское описание пустое", ""),
    _spec("localization_identifier_mismatch", "Локализация вернула не те идентификаторы", ""),
    _spec("localization_response_not_object", "Локализующий модельный ответ — не объект", ""),
    _spec("research_localization_root_missing", "В research нет корня для записи локализации", ""),
    _spec("draft_version_must_be_zero", "Draft обязан иметь version 0 (штамп — привилегия публикации)", ""),
    _spec("active_release_metadata_missing", "Сломан инвариант хранилища: нет metadata active_release", ""),
    # ── services/publication: гейт публикации ────────────────────────────────
    _spec("stale_draft", "У draft устаревший base_release — active release ушёл вперёд",
          "Пересоздай draft через save_draft без draft_id от текущего active release", llm=True),
    _spec("registry_validation_failed", "Реестр не прошёл validate на publish — детали в issues",
          "Исправь issues из репорта и повтори validate_draft(scope='release')", llm=True),
    _spec("semantic_index_failed", "Семантический индекс упал — публикация откачена (rollback)",
          "Повтори publish; при повторяющемся падении зафиксируй feedback", llm=True),
    # ── agent: инструменты, цикл, middleware, раннер-валидации ───────────────
    _spec("draft_not_found", "Draft с этим draft_id отсутствует", "Продолжай последний draft_id из save_draft", llm=True),
    _spec("published_draft_is_immutable", "Опубликованный draft неизменяем", "Начни новый draft через save_draft без draft_id", llm=True),
    _spec("invalid_draft", "Сборка снапшота не удалась — код движка в message",
          "Разбери движковую причину в message и исправь компоненты", llm=True),
    _spec("parser_not_found", "parser_id отсутствует в выбранном release/draft",
          "Возьми стабильный parser_id из active release", llm=True),
    _spec("component_not_found", "Компонент с этим именем отсутствует в выбранном release/draft",
          "Сначала inspect — работай с доказанными именами", llm=True),
    _spec("unknown_error_code", "explain: кода нет в каталоге", "Проверь написание кода", llm=True),
    _spec("invalid_response", "Финальный ParserResponse вне схемы",
          "Исправь только ParserResponse; не повторяй исследование", llm=True),
    _spec("invalid_tool_arguments", "Аргументы инструмента не прошли валидацию схемы",
          "Исправь перечисленные параметры вызова, не трогая остальные", llm=True),
    _spec("tool_execution_failed", "Инструмент упал на внутреннем исключении",
          "Не повторяй тот же вызов; зафиксируй ограничение через feedback", llm=True),
    _spec("repeated_failed_tool_operation", "Мутирующая операция с теми же аргументами третий раз подряд провалилась",
          "Это отказ цикла; измени аргументы или зафиксируй feedback", llm=True),
    _spec("agent_model_call_limit", "Исчерпан бюджет model-calls", ""),
    _spec("agent_tool_call_limit", "Исчерпан бюджет tool-calls", ""),
    _spec("agent_deadline_exceeded", "Превышен дедлайн наблюдения", ""),
    _spec("missing_log_description", "Response без log_description",
          "Заполни log_description: формат и признаки RAW без догадок", llm=True),
    _spec("missing_research_report", "extend/new_branch без ResearchReport",
          "Добавь research_report без executable parser JSON", llm=True),
    _spec("missing_unknown_feedback", "unknown без открытой blocking Feedback с этой RAW",
          "feedback(action=report, blocking=true, evidence=[RAW])", llm=True),
    _spec("research_schema_mismatch", "ResearchReport.record_schema расходится с executable record_schema",
          "Синхронизируй output contract через set_case(report_record_schema=...), чиня поля из details; "
          "отчёт целиком не пересылай; второй вариант схемы запрещён", llm=True),
    _spec("parser_execution_failed", "Указанный parser не разобрал RAW",
          "Исправь draft и повтори validate/publish", llm=True),
    _spec("ambiguous_parser_selection", "RAW не выбирает этот parser однозначно",
          "Раздели applicability или измени grammar; первый match не выбирается", llm=True),
]}


def explain_error(code: str) -> ErrorSpec | None:
    """Спецификация кода: точное совпадение, затем динамические префиксы."""
    exact = ERROR_CATALOG.get(code)
    if exact is not None:
        return exact
    best: ErrorSpec | None = None
    for spec in ERROR_CATALOG.values():
        if spec.dynamic and (code == spec.code or code.startswith(f"{spec.code}:")):
            if best is None or len(spec.code) > len(best.code):
                best = spec
    return best
