# Исследования интерпретации логов

Серия экспериментов по автоматическому пониманию RAW-логов reasoning-моделью. Во всех экспериментах сохраняются входные данные, точный prompt, финальный ответ и оценка результата. Внутренний reasoning модели не входит в исследовательские артефакты.

> Это исторический архив исследований, а не текущий runtime. Текущая Parser Registry 1.0.0 использует общие кирпичики и один versioned Registry Release в PostgreSQL/SQLAlchemy, без публичных numeric revisions и старых Registries. Текущие контракты: `docs/dag-v1-spec.md` и `docs/dag-v1-guide.md`.

## Эксперименты

| ID | Исследовательский вопрос | Основной результат | Статус |
|---|---|---|---|
| [R001](001-unconstrained-cisco-interpretation.md) | Что модель выведет без ограничений? | Cisco ASA и ACL deny распознаны, но добавлены догадки и рекомендации | Гипотеза подтверждена частично |
| [R002](002-focused-cisco-interpretation.md) | Можно ли сохранить только поля и суть события? | Два требуемых раздела сохранены, рекомендации и предположения устранены | Цель достигнута на одном примере |
| [R003](003-structured-cisco-interpretation.md) | Можно ли получить typed response вместо Markdown? | Получены `essence` и 16 полей `value/essence`; схема соблюдена, но hex снова получил неподтверждённую трактовку | Структура готова, семантика требует проверки |
| [R004](004-web-validated-cisco-interpretation.md) | Поможет ли DuckDuckGo проверять значения полей? | Модель использовала поиск и стала явно обозначать неопределённость; hex получил community-трактовку с оговоркой | Поиск работает, нужны источники на уровне полей |
| [R005](005-generic-web-validated-cisco-interpretation.md) | Сохранится ли результат без Cisco-specific prompt? | Модель сама распознала ASA и вернула 19 полей, но выполнила несколько десятков поисковых вызовов | Качество сохранено, поиск неэффективен |
| [R006](006-parser-design-review.md) | Может ли модель спроектировать контракт парсера без генерации кода? | Получены 6 решений, 52 поля, 10 особенностей и 9 грабель; есть ошибки классификации и ECS | Сильный черновик, требуется независимая проверка |
| [R007](007-structure-and-strategy-review.md) | Может ли модель строить структуру без vendor-specific prompt и выдавать стратегию только решениями? | 17 слоёв, 12 решений, 20 полей; лишняя вложенность и интеграция отсутствуют | Лучший baseline, категории полей требуют уточнения |
| [R008](008-static-dynamic-fields-review.md) | Упростит ли схему ограничение только static/dynamic? | `derived` исчез, но `severity` ошибочно static, envelope потерян, required противоречив | Диагностический результат, не новый baseline |
| [R009](009-consistent-static-dynamic-review.md) | Устранят ли явные cross-block правила потери и противоречия? | 19 полей, envelope и RAW сохранены, порты исправлены; ошибки остались только у raw и msg_id | Ближайший к рабочей спецификации результат |
| [R010](010-parser-ready-contract-review.md) | Устранят ли точечные правила raw и msg_id оставшиеся ошибки? | Обе ошибки исправлены; 17 полей, 23 слоя, 11 решений; residual сохранён | Текущий рабочий baseline |
| [R011](011-grok-parser-review.md) | Может ли модель дополнить контракт человекочитаемым Grok-парсером? | 15 конструкций и 9 слоёв получены; найдены ошибки `%%` и `second burst` | Направление верное, требуется исполнение |
| [R012](012-executed-grok-parser-review.md) | Исправит ли модель Grok после исполнения и валидации? | Исходная строка полностью разобрана, captures и residual проверены независимо; ошибка осталась в interval variant | Рабочий baseline для текущей строки |
| [R014](014-sqlite-backed-parser-review.md) | Может ли система сохранять и получать конструкции из постоянной БД? | 6 Grok и parser family сохранены в SQLite; загруженный из БД парсер успешно исполнен | Первый системный baseline |
| [R015](015-second-family-review.md) | Сможет ли система обработать вторую неизвестную строку, не сломав baseline? | Создана `syslog_acl_deny_by_group@1`; две конструкции переиспользованы, четыре добавлены; обе Family проходят регрессию | Подход подтверждён на второй строке |
| [R016](016-unified-independent-runs-review.md) | Можно ли обработать две строки независимыми запусками с одним prompt? | Два процесса без истории создали две Family; 6 конструкций; runner независимо проверяет parser и сохранение | Независимые запуски работают |
| [R017](017-semantic-search-review.md) | Можно ли находить Family, parser revisions и Grok по смыслу? | Добавлены развёрнутые описания и `semantic_embeddings_v2`; GPT-Lab `embedding` правильно ранжирует кандидатов; обе строки завершились `reuse` | Semantic search работает |
| [R018](018-cisco-corpus-review.md) | Можно ли покрыть весь Cisco corpus с пустого Registry и нуля встроенных Grok? | 1763/1763 покрыто; 9 ReAct-исследований; 3 Family, 9 revisions, 48 Grok; resume после перезагрузки успешен | Текущий системный baseline |
| [R019](019-model-quality-audit.md) | Насколько хороши parser, Grok, описания и revisions после corpus run? | Сильная архитектура и совместимость; найдены negative-case проблемы, 66 source mismatches, ошибка PRI и расхождения описаний | Аудит качества R018 |
| [R020](020-quality-gates-review.md) | Устранят ли детерминированные quality gates дефекты R019 без потери corpus? | 1763/1763 покрыто; 0 source mismatches; 49 Grok с examples; constraints, save gate и latest-first | Quality gates работают |
| [R021](021-juniper-review.md) | Перенесётся ли система на новый текстовый источник? | 26/26 Junos; 3 ReAct-исследования; новая Family; 64 Grok; устранён global/Family drift | Новый источник покрыт |
| [R022](022-unix-review.md) | Справится ли система с разнородными Unix-событиями? | 143/143; 14 ReAct-исследований; 12 новых Families; 118 Grok; независимый аудит без repair | Unix corpus покрыт |
| [R023](023-solaris-review.md) | Выдержит ли система разнообразие Solaris sshd/audit? | 67/67; 50 ReAct-исследований; 44 новых Families; 290 Grok; metadata repair и независимый аудит | Текущий исследовательский baseline |
| [R024](024-communigate-review.md) | Перенесётся ли система на CommuniGate? | Остановлено пользователем: 12/24, 11 ReAct-исследований, 7 новых Families; независимый аудит завершённых результатов пройден | Частичный эксперимент; baseline остаётся R023 |
| [R025](025-cef-pipeline-review.md) | Сможет ли модель снять envelope своим Grok и передать CEF в детерминированный codec? | Остановлено после доказательства: 66/1132, 6 ReAct-исследований, 7 pipeline-Families; 60 reuse; полный разбор 17/39 полей | Structured pipeline подтверждён частично |
| [R026](026-symantec-kv-review.md) | Выберет ли модель структурный codec для Symantec positional payload? | 1/1; выбран `grok → kv`; 26 captures; расширенные CSV/KV params проверены на 997 строках | KV pipeline подтверждён на одном наблюдении |
| [R027](027-cisco-normalization-review.md) | Можно ли добавить нормализацию после parser без изменения captures? | 18 описаний, normalization rev2; 4/4 evidence; 30/30 нормализаций; parser 1763/1763; исходный Response передан нормализатору | Минимальная normalization pipeline работает |
| [R028](028-cisco-mp-siem-mapping-review.md) | Сможет ли отдельный mapper по описаниям и semantic taxonomy собрать событие MP SIEM? | Mapping rev4: 29 mappings, 4/4 evidence, runner 1/1; 212 полей, 232 values, 222 категории; полная регрессия не запускалась | Parser → normalization → MP SIEM работает на scoped validation |
| [R029](029-cisco-pipeline-architecture-review.md) | Как объединить три агента в один pipeline и перенести исполнение в Rust+VRL? | Единый runner работает; semantic core совпал с production-событием; определены versioned Family Bundle и control/data planes | Итоговая исследовательская архитектура |
| [R030](030-rust-data-plane-review.md) | Можно ли исполнять утверждённые revisions в Rust и быстро выбирать Family? | Native Rust pipeline и Aho–Corasick shortlist работают; 10/10 tests, 4/4 exact Python parity; определён dispatch design для 10 000 Families | Rust execution baseline; масштабный индекс требует следующего этапа |
| [R031](031-cisco-end-to-end-pipeline-review.md) | Как одна Cisco-строка проходит весь путь от пустого Registry до выхода Rust? | Подробно восстановлены parser/normalizer/mapper, Bundle export, Rust startup, dispatch, 21 capture, 18 normalization descriptions, 29 mappings и финальный event | Сквозной методический отчёт на фактическом Bundle 4/2/4 |
| [R032](032-cisco-full-rust-regression-review.md) | Пройдёт ли весь Cisco corpus через Rust? | 1763/1763 mapped, failed=0; полный Python/Rust parity по captures/normalized/event без mismatches; исправлены nested duplicate captures | Полный Rust execution baseline для текущего Cisco corpus |
| [R033](033-juniper-full-rust-review.md) | Перенесётся ли полный Rust pipeline на Juniper? | 26/26 mapped, golden 3/3, полный parity без mismatches; mapping rev2 предпочитает concrete fields: username → subject.account.name, numeric protocol → protocol | Rust pipeline подтверждён на втором источнике |
| [R034](034-symantec-full-rust-review.md) | Выдержит ли Rust сложный Symantec KV corpus? | 997/997 mapped, три KV Families, golden 8/8, полный parity без mismatches; evidence-driven rev3 закрыл UDP/Outbound/Blocked/IPv6 | Полный KV execution baseline; staged learning рекомендован для corpus |
| [R035](035-self-learning-architecture-review.md) | Как система может сообщать об ограничениях и самостоятельно расширять свои capabilities? | Проект самообучающихся Registries, Taxonomy, Operations/parsing tools, reconcile, безопасной генерации кода и критериев полной автономности | Базовый Feedback Registry реализован; остальное остаётся архитектурным проектом |
| [R036](036-cisco-batch-agent-review.md) | Даст ли Drain3 + batch agent выигрыш над построчным R020 без изменения одиночного режима? | 1763/1763 покрыто; Research 9 против 10, но 7 Family вместо 3, 903 строки требуют historical fallback; найдены regression и потерянный Research | Прототип работает; преимущество и production-качество не подтверждены |
| [R037](037-logicore-mp-normalizer-production-review.md) | Как существующему агенту выпускать TEXT-правила `mp_normalizer` и fallback CONF для Saturn? | Осмотрены 8 репозиториев; зафиксированы VRL/MP capabilities, TEXT DSL, Syslog lifecycle, runtime differences, AxelNAC shadowing и отладка через saturn-tools | Подтверждён production contract и обязательные native/end-to-end gates |
| [R038](038-separated-agent-retrospective.md) | Почему разделённый и unified parser-агенты уступили исходному ReAct и какие production-гарантии стоит перенести? | Исходный ReAct покрыл AxelNAC 4/4 с повтором без модели; разделённый — 3/4 за 3,16 млн tokens; определены verification, provenance и cross-family checks снаружи исследовательского цикла | Ретроспектива завершена; рекомендован единый ReAct с независимыми проверками |
| [R039](039-react-core-baseline.md) | Работает ли parser-only ReAct baseline после архивирования WebUI, MP SIEM и Rust? | 30 tests; Cisco 1763/1763 без модели; instrumented AxelNAC 4/4 и повтор за 0,041 с без модели; preflight выявил `ambiguous_family_match` | Canonical Registry воспроизводим; алгоритмический acceptance требует R040 gates; token usage провайдера недоступен |
| [R040](040-parser-quality-gates.md) | Закрывают ли save-time, cross-family и registry acceptance gates найденные дефекты R039? | 43 tests; AxelNAC clean-1 4/4 и повтор без модели; Cisco 1763/1763 без модели и Registry issues; legacy invalid Registry отклонён | Gates подтверждены; остальные запланированные clean runs не завершены |
| [R041](041-hierarchical-parser-dag-research.md) | Устраняют ли Parser DAG и versioned Grok DAG структурные причины ambiguity и дублирования? | 81 tests; AxelNAC clean-1–4 и повторы без модели; ASA 1763/1763 и повтор без модели, 0 mismatches; Grok 31 против 49 в R020, время -15%, H4 tokens -15,4% | Структура принята; эффективность доработать: token baseline R020 недоступен, research 11 против 10 |
| [R042](042-agent-lifecycle-validation.md) | Может ли ReAct сам строить атомы, составные Grok и bundles на конкретных lifecycle-строках? | 6/6 и повтор за 0,066 с без модели; 2 Families, 3 revisions, 5 Grok; `via … suffix` и `label/value` разобраны без catch-all | Траектория принята; стоимость оптимизировать: 50 calls и 1 848 186 tokens за 6 строк |
| [R043](043-production-trajectory.md) | Подтверждаются ли correctness, capture parity и replay единого ReAct на боевых AxelNAC и Cisco? | 82 tests; два AxelNAC 4/4 и Cisco 1763/1763 с повторами без модели; flat/DAG mismatches=0; исправлен newest-wins для одинаковых DAG-путей | Correctness acceptance пройден; эффективность не доказана: Cisco 180 calls и 16 148 661 tokens против 157 и 9 028 850 в R041 |
| [R044](044-cost-resilience-and-trajectory.md) | Какова фактическая стоимость и устойчивость corpus trajectory? | Cisco/Symantec/Unix/Juniper завершены; Cisco 3/10/24, 141 calls, 8 195 811 tokens; Solaris/CommuniGate частичны | Исторический cost/trajectory baseline |
| [R045](045-trajectory-hypotheses.md) | Улучшают ли coordinator, sibling diff и recovery стоимость и структуру? | S0 3/9/19, 119 calls, 5 758 747 tokens; S1/P2 дороже; sibling full run +20,2% | S0 — лучший исторический research baseline; coordinator/sibling не приняты |
| [R046](046-canonical-family-recovery.md) | Что дают canonical merge и post-hoc recovery? | Compact S1/P2 3/11/22 и 3/10/19 только после recovery; mergefix 92/106 Grok | Recovery не является cold research или экономией tokens |
| [R047](047-dag-v1-stabilization.md) | Что доказано и как стабилизировать DAG 1.0.0? | Полная ревизия R001–R046 и первичных артефактов; выявлены persistence/parity ограничения | Историческая ревизия; финальный runtime контракт вынесен в `docs/dag-v1-spec.md` |
| [R048](048-cisco-cold-registry-quality.md) | Что доказал cold-scope Cisco и почему качество сгенерированных сущностей неоднородно? | 1763/1763 cold и replay; 5,63 млн tokens; разорванный prompt→tools→gates контракт, неатомарные Atoms, timestamp false positive; embeddings восстановлены после исправления env precedence | Сильный execution baseline; нужны architectural/semantic gates и полный embedding index |
| [R049](049-quality-remediation.md) | Устраняют ли исправления R048 дефекты prompt, tools, gates и semantic index? | Layer-only; полный semantic index; taxonomy/scoped validation; draft payload -21,5%; cold и replay 1763/1763; 84 passed | Correctness подтверждена; tokens +31%, replay ~20× медленнее |
| [R050](050-juniper-searxng-and-operator-ui.md) | Покроется ли Junos на текущей БД и поможет ли SearXNG против семантических ошибок? | Junos 26/26 и replay; найдены Cisco-якорение и ошибки zones; добавлены web_search и операторский UI; 98 passed | Execution подтверждён; семантика release 19 требует исправления; search ещё не проверен на новом Junos-прогоне |

## Общие условия ранних экспериментов

| Параметр | Значение |
|---|---|
| Модель | `deepseek-flash` |
| Температура | `0` |
| Вход | Одна встроенная строка Cisco ASA |
| Чтение файла | Не выполняется |
| Golden и внешняя документация | Не используются |
| Контур | ReAct + JSON `Response(text)` |
| Число прогонов на эксперимент | 1 |

## Сравнительный вывод

| Аспект | R001 | R002 | R003 |
|---|---|---|---|
| Понимание события | Да | Да | Да |
| Разбор по полям | Да | Да | Да, 16 объектов |
| Структурированный JSON | Нет | Нет | Да |
| Рекомендации | Да | Нет | Нет |
| Догадки о намерениях | Да | Нет | Нет |
| Догадки о конфигурации | Да | Нет | Нет |
| Осторожность с неизвестными значениями | Низкая | Выше | Низкая для hex |

**Текущий исследовательский parser baseline — R023.** Cisco, Juniper, Unix и Solaris подтверждают работу на четырёх corpus: 1999 исходных строк, 77 ReAct-исследований, 60 Families, 290 Grok. Quality gates, latest-first dispatch и global/Family consistency проходят независимый аудит.

**Текущий execution baseline — R032 + R033 + R034:** семь versioned Family Bundles исполняют Cisco, Juniper и Symantec KV в native Rust: 2786/2786 mapped, failed=0 и полный Python/Rust parity без mismatches. Масштаб 10 000 Families и production ReDoS-hardening пока не проверены; недостающие год/timezone задаются внешней лабораторной конфигурацией.

Эталонная точность всех captures, универсальность для других источников и production-качество не доказаны.
