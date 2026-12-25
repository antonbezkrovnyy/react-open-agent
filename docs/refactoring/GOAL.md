# Ночной прогон S12: pyright strict во всех Python-пакетах

## Цель

Завершить S12 полностью: включить `pyright` в режиме `strict` **вместе с tests** во всех Python-пакетах с существующей конфигурацией pyright, устранить ошибки типов без изменения поведения и оставить серию маленьких проверенных **локальных** коммитов. **Ничего не отправлять в origin и не делать force-push.**

## Исходная точка

- S10 и S11 завершены. Последний функциональный коммит классификации: `5804374`.
- Root common fast/DB и отдельные Native/MP/reference/cross-agent suites зелёные.
- В `agent_core` уже включены `strict` и tests в `pyproject.toml`, добавлена dev-зависимость `pyright`.
- Массовый `Any`-codemod был полностью откачен. Сохранились только аккуратные ручные типы:
  `DreamVerdict`, `AgentMetrics`/`AgentLimits`, `ValidationInfo`, `BaseMessage`,
  `CatalogSpec`, typed requirement protocols.
- На паузе `agent_core` имеет около **450 strict-ошибок**. Это baseline работы, а не допустимое финальное состояние.
- Остальные пакеты S12 ещё не переведены на `strict`.
- Рабочее дерево содержит незакоммиченные изменения S12. Не заменять их чужим checkout/reset.
- Untracked пользовательские документы, Workbench specs/mockup, `archives/web-2026-12-23.tar.gz` и evidence под `tmp/` не трогать и не удалять.

## Жёсткие ограничения

1. **Запрещён blanket-`Any`** и массовые аннотации `Any` ради зелёного отчёта. Использовать точные
   `Protocol`, `TypedDict`, `BaseModel`, generics, `object` с narrowing, typed JSON aliases и `cast`
   только после доказанной runtime-проверки. Существующие `Any` не размножать.
2. **Запрещено глушить ошибки конфигурацией**: никаких глобальных отключений `reportUnknown*`,
   `# type: ignore` для сокрытия долга или возврата к `basic`.
3. Не менять публичное поведение, error codes, verdict/status machines, persistence, tool schemas,
   prompts или model-facing contracts. Аннотации, влияющие на Pydantic/OpenAI schemas, проверять
   через `checks/check-tool-schema-visibility.py` и prompt goldens.
4. Слои и `AGENTS.md` пакетов обязательны к чтению. Домен не импортирует `agent_core`; `agent_core`
   не знает агентские домены. Import-linter должен остаться зелёным.
5. Не удалять evidence, traces, smoke reports или чужие изменения. Не выполнять destructive cleanup.
6. Не выдавать MP acceptance: официальные Linux `rcc` и `normalizer-cli` отсутствуют.
   Provider 429 — внешнее ограничение live smoke, а не повод ослабить gates.
7. Работать маленькими коммитами. В теле каждого коммита — только реально выполненные проверки.

## Пакеты и порядок работы

Идти от малого к большему, отдельно фиксируя каждый пакет после зелёного owning gate:

1. `src/agent_core`
2. `src/parser_agent`
3. `src/normalization_agent`
4. `src/taxonomy_agent`
5. `src/runtime_gateway`
6. `src/mp_siem_sdk`
7. `src/mpsiem_xp_converter`
8. `src/logicore_export`

В каждом пакете:

- перевести `[tool.pyright]` на `typeCheckingMode = "strict"`;
- включить production и tests (`src/...` и `tests`), исключив только `.venv`/tmp по существующей политике;
- исправить production types сначала, затем fixtures/tests;
- не останавливаться на `basic`, не исключать tests ради зелёного отчёта;
- запускать `uv run pyright` до **0 errors**, затем owning checks и только после этого коммитить.

## Проверки по пакетам

Минимум для каждого затронутого пакета:

```powershell
uv run pyright
uv run ruff check .
```

Дополнительно, где предусмотрено пакетом:

```powershell
uv run lint-imports
uv run python scripts/check_domain_docs.py
uv run python scripts/check_error_codes.py
uv run pytest -q
```

Parser/Normalization/Taxonomy: полные owning suites с их DB/acceptance маркерами.
Не запускать параллельно DB-голодные прогоны. Long suites ожидаемы и разрешены:
Normalization полный suite может занимать 15–20 минут, root DB и acceptance — сопоставимое время.

## Финальные обязательные gates

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-fast.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-db.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-native.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-mp.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-reference.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-cross-agent.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-acceptance.ps1
```

Также:

```powershell
uv run --project src/agent_core python checks/check-tool-schema-visibility.py
```

Назначение gates:

- `check-fast.ps1` и `check-db.ps1` — только common;
- Native, MP и reference — отдельные процессы/env/resources;
- Gateway — только `check-cross-agent.ps1`;
- полный Cisco acceptance выполняется отдельно, не подменяется routine suites;
- если менялось поведение loop/prompt/core — требуется live smoke затронутых consumers;
  provider 429 не считать успехом и не маскировать. Типовые правки без behavior changes не требуют
  искусственного live-прогона ради галочки.

## Коммиты и handoff

- Только локальные коммиты, **без `git push`**.
- Маленькие коммиты по пакету или по законченному логическому слою.
- В сообщении указать фактические `pyright`, ruff, import-linter, tests и DB checks.
- Если работа не закончена полностью, **не писать «S12 done»**. Создать/обновить
  `docs/refactoring/S12-HANDOFF.md` с текущими ошибками по пакетам, следующим файлом и реально выполненными
  проверками.
- После полного завершения обновить `docs/refactoring/index.md`, `PLAN-slices.md` и `PROGRESS.md`.
  `PLAN-slices.md` не удалять до S14.

## Критерий завершения

S12 считается выполненным только когда одновременно:

- все перечисленные пакеты имеют `strict` и включённые tests;
- `uv run pyright` возвращает **0 errors** в каждом пакете;
- нет blanket-`Any`, новых suppressions или скрытого исключения tests;
- owning suites и все root/common/Native/MP/reference/cross-agent gates зелёные;
- полный Cisco acceptance выполнен и зелёный;
- документация отражает реальные результаты и ограничения;
- все результаты закоммичены только локально, **origin не изменён**.
