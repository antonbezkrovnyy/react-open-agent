# R046 — Canonical Family recovery: текущее состояние и точка остановки

> Остановлено по требованию пользователя. Активных background tasks и процессов coordinator/worker/dedup нет. Новые прогоны не запускаются.

## 1. Короткий итог

Есть две разные части результата:

- **Correctness доказана:** S1 и P2 покрывают Cisco 1763/1763, replay без модели, flat/DAG parity, отсутствие ambiguity/quality/adapter/blocking issues.
- **Минимальность пока не доказана:** исходные S1/P2 используют слишком много Families/Grok и tokens. Canonical merge позволяет получить 3 Families, но dedup атомов ещё не доведён до acceptance.

Последний suite: **111 passed**.

## 2. Лучший baseline — S0

- 1763/1763 и replay без модели за 29,673 с;
- 3 Families, 9 revisions, 19 Grok;
- 9 исследований, 119 model calls;
- **5 758 747 tokens**;
- flat/DAG mismatch=0, quality/adapter/Registry issues=0, open/blocking feedback=0.

Это лучший результат по структуре и стоимости на текущий момент.

## 3. Что было исправлено по фактическим traces

### Baseline и Response

- `evaluate_candidate` мог проверять прежнюю Family по schema нового candidate. Добавлен saved baseline reference с собственными schema/constraints/Evidence.
- `Response.parser={family_id,revision}` устраняет повторную генерацию сохранённого parser и связанные `parser_not_persisted` repairs.
- CommuniGate 13 после fixes: `runner_feedback=[]`, `evaluate_candidate` 1 вместо 2, `save_parser_family` 2 вместо 3. Стоимость при этом не снизилась.

### Envelope reuse

Были найдены два независимых дефекта:

- reuse терял captures (`host` против `hostname`);
- reuse совпадал по имени payload, но не по его значению (`%ASA...` против `Deny...`).

Теперь reuse требует и все captures, и точное значение payload. Regression tests это фиксируют.

### Coordinator и errors

- Полная JSONL trace с model/tool messages, arguments/results, repairs и per-tool metrics.
- `MEMORY` checkpoint каждые 10 tool calls без отдельного model call.
- Isolated worker DB, durable manifest, attempts/resume, coordinator-only merge.
- Transient merge errors повторяются с backoff без нового research.
- Global ambiguity rollback восстанавливает Registry после неудачного merge.
- `research_failed` закрывается только после фактического global coverage.

## 4. Исходные S1/P2 — correctness есть, минимальности нет

| Метрика | R044 | S0 | S1 | P2 |
|---|---:|---:|---:|---:|
| Coverage | 1763/1763 | 1763/1763 | 1763/1763 | 1763/1763 |
| Families | 3 | 3 | 11 | 10 |
| Revisions | 10 | 9 | 14 | 14 |
| Grok | 24 | 19 | 116 | 131 |
| Model calls | 141 | 119 | 362 | 364 |
| Tokens | 8 195 811 | 5 758 747 | 16 409 817 | 16 531 549 |
| Replay | 60,321 с | 29,673 с | 28,452 с | 29,372 с |

P2 против S1: **+0,74% tokens**, поэтому лимит P2 <= S1 +20% выполнен. Acceptance «без роста Families/Grok» не выполнен.

## 5. Canonical merge — подтверждённый шаг вперёд

Реализованы:

- `dispatch_identity` по `msg_id/program`; `%ASA-4-106023` нормализуется к `106023`;
- canonical `msg_id` mapping вместо новых Families для каждой вариации;
- exact **disjoint set cover**: минимальный набор revisions без пересекающегося coverage;
- rollback, если global dispatch обнаруживает ambiguity.

На временных Registries `.tmp_logicore/r045-canonical-s1.db` и `.tmp_logicore/r045-canonical-p2.db` после исправлений получено:

- **3 Families**: `106023`, `106100`, `IPSSI`;
- **uncovered=[]**;
- **ambiguous=[]**.

Это доказывает принцип: stable message ID можно использовать как Family, а варианты хранить как revisions. Но это ещё не полный acceptance, потому что минимизация Grok не завершена.

## 6. Dedup атомов — эксперимент остановлен

Поведенческая проверка показала потенциал:

- S1: 60 из 116 atoms совпадают с R044 по accept/reject на examples;
- P2: 78 из 131.

Применение dedup выявило реальные ошибки реализации:

- внутренние `%{...}` dependencies составных patterns сначала не обновлялись;
- baseline definition подставлялся даже когда candidate не был выбран для замены;
- baseline atoms добавлялись все, а не только выбранные;
- backup `.pre-dedup.db` перезаписывался повторными вызовами;
- массовая замена ломала coverage, поэтому начата acceptance-driven версия: **одна замена → полный dispatch → rollback только этой замены**.

Обе dedup-задачи остановлены пользователем до завершения. Их итоговые accepted/rejected mappings и итоговая минимизация **не проверены и не выдаются за готовые**.

## 7. Внешние ошибки

`InternalServerError: 503 ERROR_05003` несколько раз возникал на semantic indexing. Это не parser failure. Candidates и global dispatch можно проверять без embeddings, но semantic index нужно обновлять отдельно после восстановления provider. Нельзя считать indexing завершённым там, где он был отключён для offline-проверки.

## 8. Что остаётся сделать

1. Завершить acceptance-driven dedup атомов и проверить итоговые counts. Не запускать массовую замену без rollback.
2. Проверить final S1/P2: coverage, replay, parity, ambiguity, Registry/quality/feedback, semantic index.
3. Только после этого сравнивать Grok/tokens с R044 и S0.
4. Закоммитить изменения отдельными понятными частями: tracing/fixes, coordinator, canonical merge, dedup — после соответствующих проверок.

Главная оставшаяся задача — **не новые модели и не новые runs, а аккуратное завершение безопасной минимизации Registry**.
