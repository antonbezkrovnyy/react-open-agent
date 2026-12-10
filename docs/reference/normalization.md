# Нормализатор

API-справочник по `normalization/src/normalization/`.

## Самостоятельный сервис

Normalizer использует собственный `NORMALIZATION_DATABASE_URL` и отдельную Alembic-версию `normalization_alembic_version`. Таблицы Parser не требуются: Parser Registry нужен только как внешний источник активного parser snapshot, captures и output contract. По умолчанию используется локальный `sqlite:///normalization.db`; для эксплуатации задаётся отдельный PostgreSQL DSN.

CLI устанавливается из workspace-пакета как `normalization-agent`:

```bash
normalization-agent init
normalization-agent ingest --parser-id test.auth --raw 'Accepted 22 host1'
normalization-agent research EVIDENCE_ID --task 'Build a typed normalization profile' --save --publish
normalization-agent normalize --evidence-id EVIDENCE_ID
normalization-agent research-list
normalization-agent research-search --query 'network outcome'
normalization-agent search field --query 'source port' --mode hybrid
normalization-agent inspect value_set network_outcome
normalization-agent requirement-list
normalization-agent requirement-action REQUIREMENT_ID activate --note 'Golden tests passed'
normalization-agent feedback-list
normalization-agent dream --apply
normalization-agent dream --apply --discover
```

`ingest` выполняет Parser детерминированно и сохраняет RAW, captures, trace, context и parser schema pin как Evidence. Research сохраняет результат, модельные метрики и ссылки на draft/release также при ошибке. Публикация возможна только после полной проверки definitions, positive/negative Evidence, transforms, component bindings и lineage.

Agent разделён на независимые части: `agent/loop.py` управляет ReAct и результатом, `agent/session.py` владеет локальной work и draft-операциями, `agent/tools.py` описывает tool-контракты, `agent/middleware.py` собирает метрики и structured errors, а `agent/prompts/` содержит versioned prompts. Публичная точка `normalization.agent.suggest` сохраняет прежний API.

Завершение Research допускается только через typed `NormalizationResponse {decision, parser_id, reason, state_hash, limitations}`. Runner отклоняет свободный текст, чужой parser_id и state_hash, который не совпадает с текущей work, затем возвращает модели structured recovery (не более трёх попыток). Независимый validate обязателен даже для accepted-response. Save/publish выполняет контроллер после этой проверки; модель не получает mutating tools.

Полный профиль создаётся атомарно через `upsert_definitions`: definitions и один scoped profile попадают в work одной операцией, затем выполняются preview и полный validation. Это исключает частичные профили и десятки повторных модельных шагов; точечные изменения доступны через отдельные `upsert_*`.

Fields, ValueSet, SemanticValue, Lookup, Transform, Component и Profile хранятся внутри versioned JSON snapshots и изменяются только новым release. Таблица `normalization_semantic_embeddings` содержит отдельный поисковый индекс этих определений и Research. В документы индекса попадают английские `description_en`; русские `description` остаются пользовательским представлением. `search` и `inspect` поддерживают references/parser usage, exact/semantic/hybrid-поиск и явный lexical fallback. Search возвращает компактные summaries без массивных Evidence и transform examples; полное определение доступно через `inspect`. Режим задаётся через `NORMALIZATION_SEMANTIC_MODE`, embeddings используют общие `EMBED_API_*` настройки. Публикация и переиндексация выполняются атомарно.

`normalization-agent dream` без `--apply` только анализирует Registry. Применяемый Dream детерминированно компактизирует ядро: общие transforms и components, а не отдельный Research каждого профиля. Профили используются как bindings и Evidence. Модельный Discovery запускается только при явном `--discover`; обычное применение и повторный no-op не вызывают Discovery.

Dream выполняет replay по Evidence профилей и собственной БД, канонизирует доказанные semantic drift через общие transforms, объединяет поведенчески эквивалентные определения, выделяет общие NormalizationComponent, обновляет проверенные parser pins, локализует описания RU↔EN и английские Research responses в `response_ru`, сохраняя оригинал, и удаляет только published drafts с совпадающим release hash. Timestamp maintenance при отсутствии года использует текущий год, а при отсутствии timezone — `Europe/Moscow`; явно переданные `reference_time` и `timezone` имеют приоритет. Изменения Registry публикуются одним новым release; повторный запуск без новых данных является no-op. Dream не принимает внешние datasets: работа идёт только с собственными releases, Evidence, Research, Feedback и Parser schema pins. Полная проверка исходного корпуса выполняется отдельным runtime regression, а не через вход Dream. Отсутствующие профили не исследуются молча: они остаются в `deferred_research`.

::: normalization.schemas

::: normalization.runtime

::: normalization.transforms

::: normalization.storage

::: normalization.database

::: normalization.research

::: normalization.feedback

::: normalization.service

::: normalization.semantic

::: normalization.discovery

::: normalization.semantic_maintenance

::: normalization.cli

::: normalization.localization

::: normalization.extraction

::: normalization.workbench

::: normalization.agent

::: normalization.batch

::: normalization.dream

::: normalization.text
