# RuBackup 603: границы первого MP subset

Статус: контракт реализации, не подтверждение совместимости с реальным RuBackup или MP SIEM.

## Версии

- Синтаксис и функции исследуются по официальной документации MP SIEM **28.0** в
  `docs/mp_siem_28.0/`.
- Это отдельный Taxonomy MP AST variant `mp_siem_28.0`, а не новый coordinated target и не реализация официального
  SDK runtime. Machine-readable reference извлекается из официальной документации 28.0 со provenance и отдельным
  content hash; `mp_siem_8.0` остаётся legacy reference существующего runtime и не используется для нового variant.
- `syntax_version`, taxonomy target и taxonomy reference hash фиксируются раздельно.
  Синтаксическая валидация по 28.0 не означает import-совместимость с 28.0.
- До сверки с `taxonomy.json` из целевой Knowledge Base извлечённый snapshot не считается
  официальным executable seed; до импорта также не доказано отсутствие graph conflicts.

## Поддерживаемый закрытый subset

| Область | Только необходимое для RuBackup |
|---|---|
| TEXT | Литералы, captures, direct event-field assignments, alternatives |
| Tokens | `IPV4`, `IPV6`, `HOSTNAME`, `NUMBER`, `UNTIL`, `KEYVALUE` |
| Static token value | `{msgid="603"}` как отдельный AST node, без скрытого переписывания |
| Anonymous captures | Два `{NUMBER}` без создания msgid/version/event field |
| Variables | `$version`, `$kv`; duplicate definitions запрещены |
| XP refs | `$kv["user"]`, `$kv["src"]`, `$kv["eventTime"]` |
| XP expression | `csv($kv["src"], "/", "")[0]` |
| Assignments | String constants и перечисленные dynamic expressions |
| Taxonomy | Existing reference-driven required/type/Enum/automatic/category checks |
| Identity | RuleSpec hash, syntax version, taxonomy target/reference hash, backend version |

## Обязательные static checks

1. Все expression variables определены и имеют подходящий capture type.
2. `$kv` получен через `KEYVALUE`; `$version=UNTIL(...)` не может заменить `$kv`.
3. `KEYVALUE` — терминальная TEXT-конструкция, поскольку читает вход до конца.
4. Повтор `event_src.ip` внутри одной IPv4/IPv6 альтернативы разрешён; конфликтующие
   producers вне альтернативы запрещены.
5. Все required fields имеют direct/static/body producer; отсутствие значения во время
   replay не маскируется defaults.
6. Direct/static values проверяются по taxonomy без вызова MP interpreter.
7. Dynamic target combinations ограничены RuBackup: account name → String, eventTime →
   DateTime, csv index → IPAddress.
8. Renderer не сортирует assignments, не удаляет duplicates и не исправляет candidate.
9. Parser и renderer работают только с закрытым AST; unsupported текст не сохраняется как
   непрозрачная строка.

## Что не поддерживается и не угадывается

- Общий XP parser, arithmetic/boolean expressions, `COND`, `if`, `switch`, subrules,
  произвольные функции, generic indexing и другие constant types.
- Другие tokens, token operators `?`, `+`, `*`, nested choices и general token conjunction.
- Общий escape codec. Небезопасные quote/backslash/control combinations отклоняются.
- Python-эмуляция MP tokenization, KEYVALUE, CSV или event execution.
- MP duplicate-key winner, malformed-pair handling, пустые keys/values, repeated spaces,
  quoting/escaping и explicit empty escape semantics.
- Поведение missing key, empty CSV first element, leading/trailing/consecutive `/` и invalid
  IP после `csv(...)[0]` до MP evidence.
- Naive timestamp без явного context; current time и implicit timezone запрещены.
- Вывод реальной RuBackup-совместимости из synthetic CEF fixtures.

Официальные первичные страницы:

- TEXT: `docs/mp_siem_28.0/pages/898455947.md`;
- token operators: `docs/mp_siem_28.0/pages/407035915.md`;
- KEYVALUE token: `docs/mp_siem_28.0/pages/511302027.md`;
- UNTIL: `docs/mp_siem_28.0/pages/512208651.md`;
- keyvalue function/indexing: `docs/mp_siem_28.0/pages/347137419.md`;
- csv: `docs/mp_siem_28.0/pages/347197963.md`;
- schema: `docs/mp_siem_28.0/pages/2203906443.md`;
- normalizer-cli: `docs/mp_siem_28.0/pages/678122507.md`.

## Подтверждённый official SDK replay

Независимый `src/mp_siem_sdk` собрал эту формулу через `rcc` и выполнил **6/6 synthetic cases**
через `normalizer-cli` 28.0 (`tmp/official_sdk_report.json`). Это подтверждает исполнение конкретной
формулы официальным runtime, а не только custom AST static checks. В частности, timestamp offset
сохраняется и MP выводит `.000` fractions; invalid `src` IP опускается без отклонения всего события.
Эти наблюдения относятся к synthetic corpus и не являются vendor-confirmed RuBackup coverage.

## Обязательный внешний acceptance

Синтаксический/static candidate не считается готовым MP-правилом, пока не выполнены:

1. `normalizer-cli` replay с `formulas_graph.json` и целевым `taxonomy.json`/`appendix.xp`;
2. exact non-automatic event comparison на всём corpus;
3. отдельная проверка automatic fields по MP contract;
4. импорт в тестовый MP SIEM и проверка graph conflicts;
5. replay после импорта.

При отсутствии SDK/KB/test SIEM статус — `acceptance_unavailable`, не `passed`.
