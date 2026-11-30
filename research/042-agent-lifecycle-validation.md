# R042 — ReAct lifecycle на конкретных строках: trajectory, extraction quality и составные blocks

> Проверка выполнена 2026-11-30. Это не unit-тесты, а фактический запуск ReAct на `fixtures/dag/agent_lifecycle_corpus.log` с пустым Registry и последующим повтором без модели. Цель — убедиться, что агент сам строит простые atoms, составные Grok и parser bundles без потери lexical structure.

## 1. Почему coverage оказался недостаточен

Первый agent run без extraction-quality дал формально полное покрытие первых трёх строк, но parser `syslog_pri_bare_message@1` возвращал только:

```json
{
  "priority": "34",
  "message": "<исходное значение>"
}
```

При этом:

- `alpha via TLS tunnel` не получил отдельный `transport`;
- `192.0.2.1` не был выделен как lexical IP;
- `message` служил catch-all контейнером, хотя значения имели составную структуру.

Вывод: `covered=6/6` не является доказательством корректного парсинга.

## 2. Добавленные gates

### Structured terminal bypass

Generic `string` не должен скрывать вложенную структуру. `probe_format` теперь распознаёт:

- JSON;
- CEF/CSV/KV;
- `ip:port`;
- `via … suffix`;
- IPv4/IPv6 и MAC для node diagnosis, но не как автоматическую ошибку terminal value.

Одиночный IP или MAC не считается ошибкой: это уже атомарные lexical values. Блокируется именно скрытая вложенная структура, а не само значение.

### Broad terminal capture

`.*`, `.+` и `GREEDYDATA` запрещены как terminal generic captures с `reason=broad_terminal_capture`.

Разрешены:

- intermediate payload с последующим layer/codec;
- identity payload-owner;
- явные semantic/lexical types (`ipv4`, `macaddr`, `timestamp` и т.п.).

Проверка действует на save, final Response, DAG publication и DAG dispatch.

## 3. Фактическая траектория final run

### Строка 1: `<34>alpha`

Модель создала `syslog_pri_framed_message@1` с PRI и message, а не составное поле для каждого возможного значения.

### Строка 2: `<34>alpha via TLS tunnel`

Потребовалась revision `@2`: появился `via … suffix` и отдельный `transport`.

### Строка 3: `<34>192.0.2.1`

Покрыта той же revision `@2`. Значение IP сохраняется как lexical value в `message`. Перевод в `src_ip` или иную целевую таксономию не выполняется: это normalization/mapping, а не parsing.

### Строки 4–6: `A:alpha`, `B:alpha`, `A:alpha-beta`

Модель создала pipeline `bare_key_value_pair_message@1`:

```text
record (Grok) → pair (CSV)
```

Captures:

```json
{
  "pair_text": "A:alpha",
  "field_key": "A",
  "field_value": "alpha"
}
```

Один и тот же pipeline используется для `A`, `B` и значения с suffix `alpha-beta`. Новая Family для каждого значения не создаётся.

## 4. Acceptance

| Метрика | Initial run | Повтор |
|---|---:|---:|
| Покрыто | 6/6 | 6/6 |
| Families | 2 | 2 |
| Parser revisions | 3 | 3 |
| Grok constructions | 5 | 5 |
| Model calls | 50 | 0 |
| Input tokens | 1 791 506 | 0 |
| Output tokens | 56 680 | 0 |
| Total tokens | 1 848 186 | 0 |
| Длительность | 379,004 с | 0,066 с |
| Ambiguous | 0 | 0 |
| Registry issues | 0 | 0 |
| Open / blocking feedback | 0 / 0 | 0 / 0 |

Повтор выполнен на `research/r042-agent-lifecycle-quality-v2.db` и завершился **6/6 без единого model call**.

## 5. Negative diagnostics

После прогона `IPV4` атом в Registry отсутствует. Поэтому `not-ip` и `allow not-ip` возвращают:

```json
{"status": "not_found", "name": "IPV4"}
```

Это честный результат: агент не обязан создавать атом, если его grammar не требуется для текущих observations. Нельзя выдавать отсутствие атома за `confirmed failure` парсера.

## 6. Стоимость и вывод

Первый неструктурированный baseline стоил 762 118 tokens и 173,667 с. Final run стоит 1 848 186 tokens и 379,004 с. Усиленная структура стоит дороже по времени и токенам, но теперь captures отражают составные blocks, а не opaque coverage.

Решение: **траекторию принять, стоимость продолжать оптимизировать**. Следующий фокус — сокращение лишних model calls через более точные prompts/tools и reuse окрестности, без возврата к catch-all.
