# R046 — Canonical Family recovery и merge-time minimization

> Активных research/coordinator/dedup processes нет. Post-hoc pairwise minimization остановлена как основное направление: она сокращает Registry, но не уменьшает уже потраченные research tokens.

## Принятое решение

**Основной путь разработки — sequential S0: единый React-агент, минимальные revisions и общий Grok Registry.**

- Базовый Registry для следующих экспериментов: копия `research/r045-cisco-s0.db`. Сам baseline не изменять.
- S0 принят как research baseline: 3 Families, 9 revisions, 19 Grok, 119 model calls, 5 758 747 tokens, Cisco 1763/1763.
- Основная траектория: `dispatch → search/neighborhood → execute closest → diagnosis failed layer → minimal revision → old+new Evidence validation → save → execute saved revision → Response с saved-parser reference`.
- Coordinator S1/P2 остаётся экспериментальным и не используется как основной режим: он примерно втрое дороже S0 и не доказал параллельное ускорение.
- Post-hoc pairwise dedup — только recovery-инструмент, не часть production research trajectory и не решение research cost.
- Sibling diff выключен по умолчанию. Полный Cisco run дал +20,2% tokens и +2 revisions; wrong-family guard требует отдельной проверки.
- Merge-time pruning, execution-equivalence reuse, полные traces/tool metrics, baseline hydration, saved-parser Response, envelope reuse, MEMORY checkpoints и SDK retries приняты как поддерживаемые исправления.
- Дальше улучшаем одну реальную траекторию за раз по полным traces. Новые coordinator runs запускаются только при конкретной гипотезе, способной приблизить их к S0 по tokens и структуре.
- Acceptance неизменен: сначала полное покрытие минимальным числом Families/Grok без регрессий captures/residual и прежней Evidence, затем минимальные tokens и время.

## 1. Короткий итог

Есть три разных результата, которые нельзя смешивать:

- **Correctness исходных S1/P2 доказана:** Cisco 1763/1763, replay без модели, flat/DAG parity, отсутствие ambiguity/quality/adapter/blocking issues.
- **Post-hoc recovery:** S1 сокращён до 3 Families / 11 revisions / 22 Grok, P2 — до 3 / 10 / 19. Оба compact snapshots сохраняют execution и replay и проходят порог R044=24 Grok, но это не экономия исследования.
- **Merge-time prevention:** coordinator теперь не импортирует Grok из невыбранных или переиспользованных revisions и проверяет execution-equivalence до создания новой revision. На холодном replay сохранённых candidates это даёт S1 92 Grok и P2 106 вместо 116/131, но не решает стоимость research.

Последний полный suite: **125 passed**.

## 2. Лучший исследовательский baseline — S0

- 1763/1763 и replay без модели за 29,673 с;
- 3 Families, 9 revisions, 19 Grok;
- 9 исследований, 119 model calls;
- **5 758 747 tokens**;
- flat/DAG mismatch=0, quality/adapter/Registry issues=0, open/blocking feedback=0.

S0 остаётся лучшим результатом по структуре и стоимости. Coordinator S1/P2 не доказал экономию исследования.

## 3. Подтверждённые исправления траектории

- `ParserBaseline.family_id + revision` загружает собственные schema/constraints/Evidence прежнего parser; ложный baseline regression CommuniGate 13 устранён.
- `Response.parser={family_id,revision}` устраняет повторную генерацию сохранённого parser и `parser_not_persisted` repairs.
- Envelope reuse требует все captures и точное значение payload; исправлены потери `host` и подмена `%ASA...` на `Deny...`.
- Полная JSONL trace сохраняет messages, tool args/results, repairs, response и per-tool metrics.
- `MEMORY` checkpoint каждые 10 tool calls не создаёт отдельный model call.
- Compact sibling diff остаётся экспериментальным opt-in. Полный Cisco S0 с diff: 6 924 054 tokens против 5 758 747 (+20,2%), 11 revisions против 9 при тех же 3 Families/19 Grok. Coverage/replay/parity корректны, но research cost и minimality хуже. Wrong-family guard по `msg_id` добавлен после run и отдельно не оценён.

## 4. Исходные S0/S1/P2

| Метрика | R044 | S0 | S1 | P2 |
|---|---:|---:|---:|---:|
| Coverage | 1763/1763 | 1763/1763 | 1763/1763 | 1763/1763 |
| Families | 3 | 3 | 11 | 10 |
| Revisions | 10 | 9 | 14 | 14 |
| Grok | 24 | 19 | 116 | 131 |
| Model calls | 141 | 119 | 362 | 364 |
| Research tokens | 8 195 811 | 5 758 747 | 16 409 817 | 16 531 549 |
| Replay | 60,321 с | 29,673 с | 28,452 с | 29,372 с |

P2 против S1: **+0,74% tokens**, лимит P2 <= S1 +20% выполнен. Acceptance «без роста Families/Grok» у исходных coordinator runs не выполнен.

## 5. Canonical merge

Реализованы:

- `dispatch_identity` по `msg_id/program`;
- canonical Family для stable message ID, варианты грамматики — revisions;
- exact disjoint set cover по фактическому execution;
- isolated worker DB, durable manifest, coordinator-only global writer;
- transient merge retry и global ambiguity rollback;
- повторный dispatch/regroup pending lines после merge.

Canonical-base snapshots имеют 3 Families и полное покрытие, но 116/131 Grok. Причина части раздувания: merge сначала импортировал весь worker Grok Registry, включая constructions из невыбранных revisions.

## 6. Merge-time prevention

Новый порядок merge:

```text
выбрать preferred revisions
→ для candidate проверить существующие global revisions
→ reuse при совпадающих schema/constraints и identical captures/residual на candidate evidence
→ только для действительно новой revision импортировать её Grok closure
→ сохранить parser и выполнить global verification
```

Это предотвращает две первопричины:

- Grok из отклонённых revisions больше не попадают в global Registry;
- эквивалентный уже сохранённый parser не создаёт новую revision и не тащит новые атомы.

Offline merge исходных worker candidates без модели:

| Snapshot | Families | Revisions | Grok | Coverage | Reused revisions |
|---|---:|---:|---:|---:|---:|
| mergefix S1 cold | 3 | 11 | 92 | 1763/1763 | 0 |
| mergefix P2 cold | 3 | 10 | 106 | 1763/1763 | 0 |

Сравнение с canonical-base: удалено 24/25 недостижимых constructions. Эти offline merges не являются новыми research runs и не изменяют исходные token metrics.

## 7. Post-hoc recovery — ограниченный результат

Исправлены ошибки старого dedup:

- dependencies обновляются и во внутренних Family patterns, и в global `grok_patterns`;
- явный `RESEARCH_DB`, свежий DAG для каждого verdict;
- сравнение не только coverage, но и captures/residual всех строк;
- backup не перезаписывается, незавершённый шаг восстанавливается при resume;
- accepted означает реально применённую замену, а не no-op при конфликте имени;
- одна замена → полный dispatch → rollback только этой замены.

Итоговые snapshots:

| Snapshot | Families | Revisions | Grok | Replay без модели | Flat/DAG mismatch |
|---|---:|---:|---:|---:|---:|
| S1 compact | 3 | 11 | **22** | 1763/1763, 12,526 с | 0 |
| P2 compact | 3 | 10 | **19** | 1763/1763, 13,476 с | 0 |

У обоих: uncovered=[], ambiguous=[], Registry/adapter issues=[], open/blocking feedback=0.

Оба проходят структурный порог R044: 3 Families и не более 24 Grok. Эти результаты показывают только возможность recovery. Pairwise relaxed/composite search не следует считать решением research cost или переносить в минимальную agent trajectory.

## 8. Что остаётся

1. Не продолжать pairwise regex-перебор ради скрытия структурной проблемы.
2. Не продолжать corpus-wide sibling runs без отдельной гипотезы; wrong-family guard оценивать сначала на сохранённых traces. Основной baseline для research cost — исходный S0.
3. Оценивать новые coordinator runs по S0: в первую очередь research tokens/calls, затем Families/revisions/Grok и wall time.
4. Перед promotion compact snapshots обновить semantic index; offline acceptance его намеренно не вызывал.
5. Сохранять в отчётах различие между исходными runs, mergefix replay и post-hoc recovery.

Главный вывод: **S0 пока лучше координатора; merge-time fixes устраняют конкретные утечки Registry, но не доказывают снижение стоимости параллельного исследования.**
