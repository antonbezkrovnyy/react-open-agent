# AGENTS.md — logicore_export

Правила maintainer/AI-агента для независимого read-only сервиса `latest XP -> Saturn normalization YAML`. Пользовательский контракт подробно описан в `README.md`.

## Непреодолимые границы

- Не импортировать `taxonomy_agent`, `parser_agent`, `normalization_agent`, `runtime_gateway`, `coordinated_workflow`, SQLAlchemy или их storage.
- Не читать БД напрямую. XP поставляется только через owning HTTP source.
- Только normalization. Correlation, Logstash, Ruby и target stubs запрещены.
- Не вызывать LLM, не исправлять формулы, не добавлять собственный XP parser/interpreter и не переписывать сгенерированный VRL.
- Не создавать cases, drafts, releases, migrations, export tables или server-side export state.
- Успешная конвертация не является Saturn replay, Logicore import или runtime acceptance.

## Слои и зависимости

- `domain/` — только closed immutable Pydantic models. Каждая модель имеет docstring, каждое поле — содержательный `Field(description=...)`, `extra="forbid"`.
- `services/conversion.py` — чистый deterministic batch: никаких HTTP, env, БД, часов или файлов. Может импортировать domain и публичный facade `mpsiem_xp_converter`.
- `sources/` — единственное место upstream HTTP I/O. Возвращает typed `XpFormula`, не leaks response secrets.
- `entrypoints/` — API auth, conversion invocation, downloadable responses и публичные HTTP errors.
- `config.py` — typed env binding; `public_dict()` обязан redact URLs и tokens.
- `mpsiem_xp_converter.lib` никогда не импортировать напрямую.

Import-linter контракты обязательны и не ослабляются ради удобства.

## Инварианты конвертации

- Источник — только Taxonomy с `TAXONOMY_MODE=mp`; default Factory mode отклоняет MP-only endpoint через 409.
- Источник выбирает последнюю `taxonomy_release` на `(parser_id, taxonomy reference)`; сервис не выбирает историю и не читает releases.
- Все элементы сортируются по `(parser_id, taxonomy, artifact_id)` до converter call. `taxonomy` обязателен
  в source contract и development report, чтобы одинаковые parser/release identities не смешивали references.
- `formula_sha256` обязан совпадать с SHA-256 точного UTF-8 текста. Mismatch — invalid source snapshot и общий export failure, не per-rule language failure.
- Весь набор передаётся одним `NormRulesInput` в `convert_norm_rules()`; нельзя тихо менять semantics на per-rule orchestration.
- Cardinality `converted.results == len(source)` проверяется кодом.
- Каждый converter `success` обязан иметь output rule с тем же `artifact_id`; success без emitted rule становится development `failure`.
- Валидный upstream `parser_id="appendix.xp"` зарезервирован converter как shared appendix: он не попадает в `rules`, получает `failure`, а output appendix принудительно остаётся null.
- `artifact_id -> uuid`, `parser_id -> name`; другие имена не выдумываются.
- `success` попадает в общий YAML, `failure` — только в development report с исходной диагностикой.
- Пустой набор и all-failed набор возвращают валидный YAML с `rules: []`.
- YAML получается только через `dump_norm_rules_to_string()`, не ручной сборкой.
- `source_set_sha256` покрывает отсортированные artifact/parser/reference/release/formula identities; converter version указывается отдельно.

## HTTP-контракт

- `GET /v1/normalization.yml` и `/v1/results.json` — on-demand read-only requests без сохранения export.
- Оба attachment response содержат `X-Source-Set-Sha256`; клиент сравнивает его при раздельном скачивании.
- Per-rule failures не меняют HTTP 200 и не отменяют успешные правила.
- Bearer auth использует constant-time comparison; readiness не содержит секретов.
- Docker healthcheck использует `/health/live`, не MP readiness: unsupported Factory остаётся 503 на
  `/health/ready`, но не блокирует Native stack. Live endpoint не вызывает source.
- Readiness обязан вызывать lightweight owning `/health/ready`: только `mode=mp` + `target_mode=mp` даёт
  `ready`; incompatible runtime — 503 `unsupported`, transport/contract failure — 503 `unavailable`.
  Нельзя возвращать `ok:true` по одному факту запуска процесса или скачивать formulas ради readiness.
- Source transport/contract failure — 503; unexpected assembly — 500; authentication — 401.
- Наружу только allowlisted `ok/error/exception_type`: никаких DSN, внутренних URL, bearer tokens, upstream bodies или traceback.

## Изменения публичных контрактов

- Новый machine error code: добавить в `ERROR_CATALOG`, recovery/описание и тест с bare literal, который проходит через реальный emitter.
- Изменение source schema, YAML identity, report fields, endpoint path/status требует синхронного обновления `README.md` и тестов.
- Новые поля/операции — только с реальным consumer; «на будущее» запрещено.
- При обновлении `mpsiem_xp_converter` сначала читать его `AGENTS.md`; затем прогнать тесты обоих пакетов.

## Проверки

```powershell
uv sync
just test
just test-fast
```

Перед завершением изменения обязателен полный `just test`. Для packaging/Docker дополнительно `uv build` и standalone Docker build. После изменений source contract или Compose обязателен `uv run --project src/taxonomy_agent python checks/smoke-logicore-export.py`: отдельные Compose project/volumes и synthetic seed, без существующих реестров. Live LLM smoke не нужен: LLM loops отсутствуют.
