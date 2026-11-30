# R043 — Production trajectory единого ReAct на AxelNAC и Cisco

> Начато 2026-12-01. Проверяется не только покрытие, но и корректность captures, минимальная структура, повтор без модели и стоимость. Промпт/tools меняются только по фактическим дефектам траектории.

## 1. Acceptance

- Два независимых AxelNAC clean run: 4/4 и повтор каждого без model calls.
- Полный Cisco clean run: 1763/1763 и повтор без model calls.
- `transport` и lexical IP не теряются в opaque terminal.
- `ambiguous=0`, `Registry issues=[]`, `open blocking feedback=0`.
- Flat/DAG captures mismatch=0.
- `structured_terminal_bypass` и `broad_terminal_capture` не пропускаются на save/dispatch.
- Families/revisions/Grok/model calls/tokens/duration сравниваются с R020/R042, а не выдаются за победу автоматически.

## 2. Исходные точки

### AxelNAC R040 clean-1

- 4/4, 1 Family, 3 revisions, 17 Grok;
- 50 model calls, 1 987 145 tokens, 449,645 с;
- повтор 0,077 с.

### AxelNAC R041 clean-4

- 4/4, 1 Family, 3 revisions, 17 Grok;
- 37 model calls, 1 681 592 tokens, 409,718 с;
- повтор 0,061 с.

### Cisco R020

- 1763/1763, 3 Families, 12 revisions, 49 Grok;
- 10 исследований с моделью, 2321,44 с;
- token usage недоступен.

### Cisco R041 clean-1

- 1763/1763, 3 Families, 11 revisions, 31 Grok;
- 157 model calls, 9 028 850 tokens, 1974,171 с;
- повтор 13,454 с, 0 flat/DAG mismatches.

### Lifecycle R042

- 6/6 и повтор 0,066 с без модели;
- 2 Families, 3 revisions, 5 Grok;
- 50 model calls, 1 848 186 tokens, 379,004 с.

## 3. Проверенный AxelNAC clean-1

| Метрика | Initial run | Повтор |
|---|---:|---:|
| Покрыто | 4/4 | 4/4 |
| Families | 1 | 1 |
| Parser revisions | 3 | 3 |
| Grok constructions | 18 | 18 |
| Model calls | 42 | 0 |
| Input tokens | 1 860 529 | 0 |
| Output tokens | 81 971 | 0 |
| Total tokens | 1 942 500 | 0 |
| Длительность | 395,439 с | 0,073 с |
| Ambiguous / Registry issues | 0 / 0 | 0 / 0 |
| Open / blocking feedback | 0 / 0 | 0 / 0 |

Повтор использует `radius_auth_login_verdict_syslog@3` для всех строк. В TLS-строке получен отдельный `client_transport="TLS tunnel"`. Flat/DAG сверка фактических captures на копии Registry: **4/4, mismatches=0**, adapter issues отсутствуют.

Артефакты: `research/r043-axelnac-clean-1.db`, `-initial.summary.json`, `.summary.json` и соответствующие progress.

## 4. Pre-fix failure AxelNAC clean-2 и исправление

Первый независимый clean-2 сохранён как `research/r043-axelnac-clean-2.db` и не выдаётся за успешный. На строке 4 он завершился `ambiguous_family_match`: dispatch вернул revisions `@4` и `@2` одной Family вместо newest `@5`.

Причина подтверждена на копии Registry без модели. SQLite отдаёт revisions newest-first. Одинаковые DAG-пути `@5/@4` и `@3/@2` объединяются по signature, но последующая более старая запись затирала новую. В результате latest-match исчезал, а fallback возвращал сразу несколько старых revisions.

Regression test `test_matching_bundles_prefers_newest_identical_path` воспроизводит порядок newest-first. Коммит `520c83b` сохраняет для одинакового DAG-пути только newest match. После исправления **82 tests passed**; на копии failed Registry все 4 строки выбирают только `@5`, TLS получает `transport="TLS tunnel"`.

В feedback этого failed run модель сообщила `validator_patterns_snapshot_mismatch`. Это не подтвердилось как дефект validator: последний сохранённый Response побайтово совпал с `@5` по patterns/layers/record_schema/constraints, а `validation.check_response` вернул `None`. Само сообщение модели не считается доказательством ошибки без воспроизведения.

Первый Cisco run `research/r043-cisco-clean-1.db` был остановлен на строке 104 после исправления dispatch, чтобы не тратить model calls на pre-fix версии. Он не является acceptance run.

## 5. Проверенный AxelNAC clean-2 после исправления

Registry: `research/r043-axelnac-clean-2-retry.db`. Pre-fix Registry не использовался повторно: исследование началось с новой пустой БД.

| Метрика | Initial run | Повтор |
|---|---:|---:|
| Покрыто | 4/4 | 4/4 |
| Families | 1 | 1 |
| Parser revisions | 3 | 3 |
| Grok constructions | 14 | 14 |
| Model calls | 39 | 0 |
| Input tokens | 1 653 084 | 0 |
| Output tokens | 73 215 | 0 |
| Total tokens | 1 726 299 | 0 |
| Длительность | 360,856 с | 0,073 с |
| Ambiguous / Registry issues | 0 / 0 | 0 / 0 |
| Open / blocking feedback | 0 / 0 | 0 / 0 |

Повтор использует `nas_radius_login_result_syslog@3` для всех строк. В TLS-строке получен отдельный `transport="TLS tunnel"`. Flat/DAG сверка фактических captures на копии Registry: **4/4, mismatches=0**, adapter issues отсутствуют.

Первый post-fix Cisco run на `research/r043-cisco-clean-1-fixed.db` остановился на строке 104 с `OpenAIConnectionError` во время model call. До сбоя было 4 исследования, 2 Families / 4 revisions; первые 103 строки дали `flat/DAG mismatch=0`. Это внешний сбой соединения, а не доказанный parser/tool дефект: prompt/tools не менялись. Failed Registry и `research_failed` feedback сохранены и не выдаются за acceptance.

Для полного Cisco acceptance с непрерывными метриками выполнен новый clean run `research/r043-cisco-clean-2.db` с пустого Registry. Initial summary/progress и отдельный повтор сохранены; результаты приведены в разделе 8.

На копии failed Registry дополнительно проверен `NodeDiagnosis` для ICMP-строки: он правильно определяет failed message-layer, parent envelope captures и `input_path=payload`, но возвращает пустой `matched`, полный payload как `residual` и `grok=[]`. Обязательный `/port` из TCP/UDP grammar отсутствует в ICMP, однако diagnosis не локализует этот атом. Это ограничение точности подсказки, а не причина `OpenAIConnectionError`; оно учитывается при оценке стоимости траектории.

## 6. Контрольный replay R042

После исправления сохранённый R042 Registry прошёл **6/6 без model calls за 0,068 с**, с нулём ambiguous, Registry issues и open/blocking feedback. `<34>alpha via TLS tunnel` сохраняет `transport`, `<34>192.0.2.1` — lexical IP в `message`, `A:alpha-beta` разбирается тем же KV pipeline без новой Family и без catch-all. Это подтверждает совместимость fix с lifecycle fixtures, а не заменяет production runs.

Финальный post-fix replay первого AxelNAC также прошёл **4/4 без модели за 0,097 с** и выбрал `@3` для всех строк.

## 7. Стоимость AxelNAC

| Метрика | R040 clean-1 | R041 clean-4 | R043 clean-1 | R043 clean-2 |
|---|---:|---:|---:|---:|
| Families | 1 | 1 | 1 | 1 |
| Parser revisions | 3 | 3 | 3 | 3 |
| Grok constructions | 17 | 17 | 18 | 14 |
| Model calls | 50 | 37 | 42 | 39 |
| Total tokens | 1 987 145 | 1 681 592 | 1 942 500 | 1 726 299 |
| Длительность | 449,645 с | 409,718 с | 395,439 с | 360,856 с |
| Replay | 0,077 с | 0,061 с | 0,073 с | 0,073 с |

Относительно R040 clean-2 сократил model calls на **22,0%**, tokens на **13,1%**, duration на **19,7%**. Clean-1 дал **-16,0% calls**, **-2,2% tokens**, **-12,1% duration**. При этом оба R043 runs дороже R041 clean-4 по calls и tokens: variance остаётся, стабильное улучшение относительно всех предыдущих runs не доказано.

R042 стоил 50 calls / 1 848 186 tokens на другом lifecycle corpus из шести строк. Его replay подтверждает совместимость, но прямое сравнение стоимости исследования разных corpus некорректно.

## 8. Полный Cisco clean и повтор

Registry: `research/r043-cisco-clean-2.db`. Initial summary/progress сохранены с суффиксом `-initial`, текущие summary/progress относятся к отдельному повтору.

| Метрика | Initial run | Повтор |
|---|---:|---:|
| Покрыто | 1763/1763 | 1763/1763 |
| Research текущего запуска | 12 | 0 |
| Families | 4 | 4 |
| Parser revisions | 12 | 12 |
| Grok constructions | 35 | 35 |
| Model calls | 180 | 0 |
| Input tokens | 15 548 812 | 0 |
| Output tokens | 599 849 | 0 |
| Total tokens | 16 148 661 | 0 |
| Длительность | 2567,470 с | 18,299 с |
| Ambiguous / Registry issues | 0 / 0 | 0 / 0 |
| Open / blocking feedback | 0 / 0 | 0 / 0 |

Итоговые Families: `cisco_asa_106100_acl_verdict` (3 revisions), `cisco_asa_106100_acl_interval_hits` (1), `cisco_asa_106023_acl_deny` (7) и `cisco_ftd_ipssi_connection_event` (1). Последний формат использует KV pipeline и даёт 33 captures, а не скрывает поля в opaque message.

Независимая проверка всех **1763 RAW** на копии Registry:

- `capture_mismatch_count=0`, `ok_mismatch_count=0`, `selection_mismatch_count=0`;
- `flat_uncovered=[]`, `dag_uncovered=[]`, `ambiguous=[]`;
- `quality_issue_lines=[]`, `adapter_issues=[]`, `registry_issues=[]`;
- open blocking feedback = 0;
- `src_ip="131.9.85.43"` и `dst_ip="191.189.210.52"` сохранены в полях типа `ipv4`.

Таким образом, полный flat/DAG parity и сохранение lexical IP подтверждены фактическим execution, а не только числом captures.

## 9. Gates и feedback

Финальный `uv run pytest -q`: **82 passed**. Среди них есть отдельные проверки `structured_terminal_bypass` на Response/save, `broad_terminal_capture` и запрет opaque terminal на DAG publication/dispatch. Полный Cisco execution дополнительно дал ноль extraction-quality issues.

В accepted Registries весь feedback создан runner и разрешён после независимой проверки Response:

- AxelNAC clean-1: 3 resolved `parser_not_persisted`;
- AxelNAC clean-2: 2 resolved `parser_not_persisted`;
- Cisco: 13 resolved — 10 `parser_not_persisted`, по одному `contract_source_mismatch`, `grok_pattern_validation_failed` и `invalid_response`.

Открытого и blocking feedback в accepted Registries нет. Pre-fix/failed Registries и их ошибки сохранены отдельно и не смешаны с acceptance.

## 10. Эффективность и решение

| Метрика | Cisco R020 | Cisco R041 | Cisco R043 clean-2 |
|---|---:|---:|---:|
| Families | 3 | 3 | 4 |
| Parser revisions | 12 | 11 | 12 |
| Grok constructions | 49 | 31 | 35 |
| Research с моделью | 10 | 11 | 12 |
| Model calls | недоступно | 157 | 180 |
| Total tokens | недоступно | 9 028 850 | 16 148 661 |
| Длительность | 2321,440 с | 1974,171 с | 2567,470 с |
| Replay без модели | отдельно не сравнивался | 13,454 с | 18,299 с |

Против R020 сохраняется выигрыш по Grok: **35 вместо 49 (-28,6%)**, при одинаковом числе revisions, но на одну Family и два исследования больше; duration выше на **10,6%**. Сравнение tokens недоступно.

Против R041 структура не стала минимальнее: +1 Family, +1 revision, +4 Grok. Дополнительная `cisco_asa_106100_acl_interval_hits` отделена от `106100_acl_verdict`. Model calls выросли на **14,6%**, tokens на **78,9%**, duration на **30,1%**, replay на **36,0%**.

**Решение: correctness acceptance на текущих AxelNAC, lifecycle и Cisco corpus пройден. Эффективность и универсальная минимальность структуры не доказаны.** Это воспроизводимый parser baseline, но не оптимизированная замена R041.

Следующий приоритет — уменьшать стоимость исследований и лишние repair cycles, локализовать отсутствующие атомы вроде `/port` в NodeDiagnosis и проверять, когда interval-вариант должен быть revision существующей Family, а не новой Family. Эти улучшения требуют отдельных фактических runs и не выдаются за выполненные в R043.
