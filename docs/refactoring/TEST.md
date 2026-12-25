Лучше разделить **не все тесты подряд**, а по уровням: общие deterministic tests один раз, mode-specific suites — строго с разными env и БД.

### 1. Явные конфигурации

| Режим | Env |
|---|---|
| **Native / Factory** | `PARSER_TARGET_MODE=native`, `NORMALIZATION_MODE=native`, `TAXONOMY_MODE=factory`, `RUNTIME_TAXONOMY_MODE=factory`, `TAXONOMY_TARGET_MODE=native` |
| **MP SIEM** | `PARSER_TARGET_MODE=mp`, `NORMALIZATION_MODE=mp`, `TAXONOMY_MODE=mp`, `RUNTIME_TAXONOMY_MODE=mp`, `TAXONOMY_TARGET_MODE=mp`, `TAXONOMY_REFERENCE=mp_siem_28.0` |

Env нужно задавать **внутри тестового процесса**, чтобы пользовательский `TAXONOMY_MODE=mp` не влиял на Native tests.

### 2. Разделение suites

```text
tests/
  shared/          # домен, hashes, migrations, общие contracts
  native/          # Factory Core, modules, archive, Iceberg, complete events
  mp/              # flat MP event, taxonomy reference, XP, official SDK
```

Можно временно использовать `@pytest.mark.native` и `@pytest.mark.mp`, но **одного marker для Docker/БД недостаточно**: нужны отдельные Compose projects/volumes.

### 3. Отдельные runtime-контуры

```text
Native: log-runtime-native-test + отдельные volumes
MP:     log-runtime-mp-test     + другие volumes
```

Это обязательно, потому что одна физическая БД не должна содержать два active semantic registry.

Проверки формы ответа тоже разные:

- Native: `core + applied_modules + lineage + releases`;
- MP: плоский `event`, `taxonomy`, `unmapped_normalized`, `mp_artifact`;
- Factory не делает fallback в MP и наоборот.

### 4. CI/gates

```text
shared unit + migrations       → один раз
native unit/integration        → Factory env
MP unit/integration            → MP env
native Docker/live             → отдельный job
MP Docker/live + official SDK  → отдельный job
```

Live LLM routine fast не нужен; он запускается отдельно для каждого режима с проверкой `open_feedback=0`.

Главное: **не гонять весь набор дважды**. Общие contracts проверяются один раз, а различаются только semantic/runtime suites и их изолированные окружения.