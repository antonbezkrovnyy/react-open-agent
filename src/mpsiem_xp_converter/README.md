# mpsiem-xp-converter

Вендоренный конвертер правил MaxPatrol SIEM в VRL/YAML для Saturn. В монорепо его потребителем является независимый пакет [`logicore_export`](../logicore_export/README.md), который использует **только normalization**.

Пакет не подключается к MP SIEM, Taxonomy, БД или Логикору. На входе — текст `formula.xp`, на выходе — YAML и статусы конвертации.

## Источник и локальные отличия

Upstream: `https://gitlab.jet.su/axel-pro/logiq/mpsiem-xp-converter`.

Точный commit, список изменений и замечание об отсутствии LICENSE в исходном архиве зафиксированы в [`VENDORED.md`](VENDORED.md). Полный исходный README сохранён в [`UPSTREAM_README.md`](UPSTREAM_README.md); его команды установки и Docker относятся к исходному репозиторию, а не к этому пакету.

Локальные изменения только инфраструктурные:

| Изменение | Причина |
|---|---|
| Poetry заменён на `uv` + Hatch | Единый tooling монорепо |
| `pydantic` → `pydantic.v1` | Сохранение исходных v1-моделей на общем Pydantic 2 |
| Удалён неиспользуемый `curses.ascii.isascii` | На Windows отсутствует `_curses`; call sites не было |

Грамматика, AST, normalization translator и формат генерируемого VRL не изменялись.

## Установка и проверка

Требуется Python 3.14 и `uv`.

```powershell
cd src/mpsiem_xp_converter
uv sync
just test       # Ruff + полный upstream pytest
just test-fast  # только pytest
```

Можно вызвать команды без `just`:

```powershell
uv run ruff check .
uv run pytest -q
```

Тестовый набор включает normalization и сохранённый upstream correlation-код. Предупреждения SLY о grammar conflicts и отдельные `SyntaxWarning` в исторических fixtures не являются ошибками прогона.

## Структура

| Путь | Назначение |
|---|---|
| `src/mpsiem_xp_converter/__init__.py` | Единственный поддерживаемый публичный фасад |
| `models.py` | Входные модели и per-rule результаты |
| `converter.py` | Диспетчеризация правил и сбор per-rule ошибок |
| `dump.py` | YAML/JSON serialization, в том числе YAML в строку |
| `cli.py` | CLI `dump` |
| `lib/xp_converter/` | XP lexer/parser, AST, VRL translator, field casts, XML lowering |
| `lib/mpsiem_corr_rules_translator/` | Сохранённый upstream correlation-транслятор; потребителя в монорепо нет |
| `lib/mpsiem_lang_deprecated/` | Неиспользуемый upstream legacy-код |
| `tests/` | Полный набор исходных тестов и fixtures |

Всё под `mpsiem_xp_converter.lib` — внутренняя реализация. Внешний код должен использовать только импорты верхнего уровня `mpsiem_xp_converter`.

## Normalization API

```python
from mpsiem_xp_converter import (
    NormRuleInput,
    NormRulesInput,
    convert_norm_rules,
    dump_norm_rules_to_string,
)

source = NormRulesInput(rules=[
    NormRuleInput(
        id="artifact-1",
        name="parser.example",
        formula="TEXT = '{$a=WORD}'\nmsgid = $a\n",
    )
])

converted = convert_norm_rules(source)
yaml_text = dump_norm_rules_to_string(converted)

for result in converted.results:
    print(result.id, result.status, result.error_message)
```

### Вход

`NormRulesInput.rules` — список `NormRuleInput`:

- `id` — необязательный идентификатор; в Logicore Export сюда передаётся `artifact_id`;
- `name` — имя правила; в Logicore Export сюда передаётся `parser_id`;
- `formula` — точный текст `formula.xp`; пустая или отсутствующая формула получает `failure`.

Посторонние поля MP SIEM export игнорируются. Правило с именем `appendix.xp` обрабатывается особым образом и пополняет верхнеуровневый `appendix` выходного YAML.

Поддерживаемые форматные строки:

- `TEXT` / `!TEXT`;
- `JSON` / `!JSON`;
- `TABULAR` / `!TABULAR`;
- `EVENTLOG`;
- `XML` / `!XML`.

Поддерживаются `COND`, подформулы, общий appendix и вычисления/присваивания, реализованные upstream parser. Подробная грамматика и edge cases описаны в [`UPSTREAM_README.md`](UPSTREAM_README.md).

### Выход

Для примера выше документ выглядит так:

```yaml
---
appendix: null
rules:
- name: "parser.example"
  uuid: "artifact-1"
  subformulas: null
  rule_info:
    grok:
      kind: TEXT
      pattern: "{$a=WORD}"
    condition: null
    body: |
      ."msgid" = mp_string(."$a")
...
```

`dump_norm_rules_to_string()` возвращает строку. `dump_norm_rules()` дополнительно умеет писать в путь или открытый текстовый поток.

### Ошибки по правилам

Каждый входной элемент получает ровно один результат в `converted.results`, в исходном порядке:

- `status: success` — правило добавлено в `converted.rules` и YAML;
- `status: failure` — правило исключено из YAML, причина находится в `error_message`;
- ошибка одного правила не прерывает остальные;
- исходные сообщения конвертера сохраняются на русском;
- конвертер не пытается исправить формулу и не вызывает LLM.

Если все правила неуспешны, YAML остаётся валидным и содержит `rules: []`.

## CLI

```powershell
cd src/mpsiem_xp_converter
New-Item -ItemType Directory -Force tmp
uv run mpsiem-xp-converter dump `
  --type normalization `
  --input ./tests/fixtures/_inputs/input_normalization.json `
  --output ./tmp/normalization.yml `
  --results ./tmp/results.json
```

CLI завершается с кодом `0` даже при частичных per-rule ошибках. Автоматизация обязана читать `--results`, а не полагаться только на exit code.

## Что успешная конвертация не доказывает

Полученный YAML предназначен для Saturn и использует `mp_*` helpers (`mp_get`, `mp_xml_get`, `mp_ipaddr`, `mp_csv`, `mp_datetime` и другие), а также соответствующие `grok.kind`.

Этот пакет **не выполняет YAML**. Успешная конвертация не подтверждает:

- наличие helpers в конкретной сборке Saturn/Логикора;
- совпадение runtime-семантики с MP SIEM;
- загрузку или публикацию правила в Логикор;
- прохождение прикладного replay на логах.

## Обновление vendored-кода

Порядок обновления и обязательные проверки описаны в [`AGENTS.md`](AGENTS.md). После обновления необходимо прогнать не только тесты этого пакета, но и тесты `logicore_export`.
