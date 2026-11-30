# R039 — Parser-only baseline единого ReAct после архивирования полного стека

> Проверка выполнена 2026-11-30. Полный стек сохранён в `archive/full-stack`, активный `main` сокращён до единого ReAct parser-агента, Grok/pipeline и Parser Registry. Архивирование и Cisco baseline подтверждены. Канонический instrumented AxelNAC baseline покрыл 4/4 и повторился без модели за 0,041 с. Дополнительный preflight выявил nondeterministic cross-family ambiguity; он сохранён как отдельный негативный результат.

## 1. Границы эксперимента

Архивирующий коммит: `a8f4878 Archive non-parser application contours`. Из активного контура удалены WebUI, MP SIEM-specific parsing/normalization/mapping/taxonomy, `mp_text`, native-валидация, Rust и связанные тесты/artifacts. Полный снимок доступен в `archive/full-stack` на коммите `15fe7bc`.

В активном контуре оставлены:

- единый ReAct-исследователь;
- Grok и универсальные structured pipelines;
- CEF/KV/CSV codecs и `probe_format`;
- Parser/Grok Registry и semantic reuse;
- latest + historical parser dispatch;
- parser feedback и corpus runners.

Normalization и mapping не вызываются из `agent.py`, `corpus.py`, `batch_corpus.py`, `runtime.py` или активных tools. Runtime отклоняет non-research target.

## 2. Characterization и archive checks

Коммит `036096d Add parser core baseline harness` добавил проверки:

- fullmatch и residual Grok;
- вложенные Grok layers;
- validation executed + persisted Response;
- отказ для unpersisted Response и неизвестного structure path;
- идемпотентное сохранение и конфликт revision;
- latest + historical fallback;
- generic pipeline probe и KV codec;
- только `grok`/`pipeline` в ParserDefinition;
- отсутствие archived tools и отказ archived target;
- сбор model usage в `AIMessage.usage_metadata`.

Итог полного набора: **30 passed**. Тесты используют временную SQLite и не требуют живой модели.

Summary corpus теперь содержит `model_calls`, `input_tokens`, `output_tokens`, `total_tokens`, `token_usage_status`, `covered_this_run`, `researched_this_run` и `metrics_scope=current_run`. Эти поля отделяют метрики текущего процесса от накопленной progress-истории.

## 3. Cisco baseline

Исходный Registry: копия `research/r020-corpus.db`, чтобы не изменять исторический R020. Актуальный parser-only runner выполнен на копии `research/r039-cisco-baseline.db`.

| Метрика | Результат |
|---|---:|
| RAW | 1763 |
| Покрыто текущим запуском | 1763 |
| Непокрыто | 0 |
| Research текущего запуска | 0 |
| Model calls | 0 |
| Tokens | 0 |
| Families | 3 |
| Parser revisions | 12 |
| Grok constructions | 49 |
| Длительность | 42,189 с |

Результат: **Cisco 1763/1763 покрыто сохранённым Registry без модели**. MP mapping, normalization и Rust parity не проверялись и не входят в этот baseline.

Артефакты: `research/r039-cisco-baseline.db`, `research/r039-cisco-baseline.progress.jsonl`, `research/r039-cisco-baseline.summary.json`.

## 4. AxelNAC preflight: первый чистый прогон

Вход: `fixtures/axelnac/raw.log`, четыре реальные строки, пустой Registry `research/r039-axelnac-baseline.db`.

| Метрика | Результат |
|---|---:|
| RAW | 4 |
| Покрыто после исследования | 4 |
| Непокрыто | 0 |
| Reuse без модели | 1 |
| Research с моделью | 3 |
| Families | 2 |
| Parser revisions | 4 |
| Grok constructions | 15 |
| Длительность | 507,869 с |
| Open feedback на завершение | 2, оба non-blocking |

Первый прогон завершился **4/4 без uncovered**, но это не доказывает однозначный dispatch. Два non-blocking feedback описывают несогласованные positive examples в сохранённых Grok metadata.

Первый запуск был начат до instrumentирования runner, поэтому его фактические token counts не сохранены. Они не восстанавливаются оценкой.

Артефакты первого прогона: `research/r039-axelnac-initial.summary.json` и `research/r039-axelnac-initial.progress.jsonl`.

## 5. AxelNAC preflight: повтор и обнаруженный дефект

Повтор того же Registry остановился на первой строке:

```text
ambiguous_family_match:
- nas_syslog_auth_login_incorrect@1
- nas_syslog_auth_login_ok@3
```

Обе Families возвращают по 13 captures для RAW с `Login OK`. Причина подтверждена фактическими parser definitions:

- `AUTH_ACTION_PHRASE = [A-Za-z]+(?: [A-Za-z]+)*` принимает и `Login OK`, и `Login incorrect`;
- у обеих Families `constraints=[]`;
- отсутствует `equals` на `action` или эквивалентное детерминированное ограничение dispatch.

Первичная verify-фаза проверяла только наличие match, поэтому завершилась 4/4. Повторный основной цикл дополнительно отклоняет несколько Family matches и обнаружил пересечение.

Следовательно:

- первичное покрытие **4/4 подтверждено**;
- повтор без модели **не проходит**;
- Families вручную не исправлялись, чтобы сохранить фактический baseline;
- cross-family/anchor constraints нужно учитывать раньше остальных последующих улучшений.

## 6. Канонический instrumented AxelNAC baseline

Отдельный чистый Registry `research/r039-axelnac-instrumented.db` использовался для повторного baseline на instrumented runner.

Первый прогон:

| Метрика | Результат |
|---|---:|
| RAW | 4 |
| Покрыто после исследования | 4 |
| Непокрыто | 0 |
| Reuse без модели | 1 |
| Research с моделью | 3 |
| Families | 1 |
| Parser revisions | 3 |
| Grok constructions | 14 |
| Model calls | 41 |
| Token usage | `unavailable` — провайдер не вернул usage metadata |
| Длительность | 254,948 с |
| Open feedback | 1, non-blocking |

Повтор того же Registry:

| Метрика | Результат |
|---|---:|
| Покрыто текущим запуском | 4/4 |
| Research текущего запуска | 0 |
| Model calls | 0 |
| Tokens | 0 |
| Длительность | 0,041 с |
| Captures по строкам | 13, 12, 14, 14 |
| Dispatch | `nas_syslog_auth_login_ok@3` для всех строк |

Канонический acceptance выполнен: **4/4, повтор полностью без модели, одна Family и три revisions**. Фактические token counts первого исследования недоступны у провайдера; `model_calls=41` зафиксирован, а отсутствие usage не выдаётся за нулевое потребление. Повтор имеет нулевые calls/tokens, поскольку модель не вызывалась.

Артефакты:

- `research/r039-axelnac-instrumented-initial.summary.json` — первый прогон;
- `research/r039-axelnac-instrumented.summary.json` — повтор;
- `research/r039-axelnac-instrumented-initial.progress.jsonl` — progress первого прогона;
- `research/r039-axelnac-instrumented.progress.jsonl` — progress обоих запусков;
- `research/r039-axelnac-instrumented.db` — Registry для воспроизведения повтора.

## 7. Итоговый статус

| Критерий | Статус |
|---|---|
| Полный стек сохранён в `archive/full-stack` | Выполнено |
| `main` не содержит активных WebUI/MP/Rust/normalization/mapping контуров | Выполнено |
| Characterization и archive tests | 30 passed |
| Cisco 1763/1763 без модели | Выполнено |
| Канонический AxelNAC первичное покрытие 4/4 | Выполнено |
| Канонический AxelNAC повтор без модели | **Выполнено: 4/4 за 0,041 с** |
| Model calls канонического исследования | 41 |
| Токены канонического исследования | `unavailable` у провайдера |
| Токены канонического повтора | 0 |
| Preflight AxelNAC | 4/4, но повтор остановился на `ambiguous_family_match` |

Parser-only baseline воспроизводим на каноническом instrumented Registry. Одновременно preflight доказывает, что другой модельный запуск может создать пересекающиеся Families и сделать повтор невозможным. Независимый аудит дополнительно нашёл невалидный positive example `NAS_CLIENT_TYPE` даже в каноническом Registry. Поэтому успешный повтор является свойством конкретного Registry, а не подтверждением корректности алгоритма. Недостающие save-time, cross-family и registry acceptance gates перенесены отдельно в R040.
