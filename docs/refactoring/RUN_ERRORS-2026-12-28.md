# Сводка ошибок по всем прогонам (2026-12-28)

Источник: журналы runner'а (family_failed по всем run-id) + открытые фидбеки агентов из обеих БД
(runner-cisco 19433, runner-t34 19533). Сборка: `tmp/collect_run_errors.py`, сырой вывод: `src/parser_agent/tmp/run_errors_digest.txt`.

## 1. Итоги прогонов

| Прогон | Семьи ok/failed | Комментарий |
|---|---|---|
| cisco-final3 | 8/4 | coverer-баг runner (исправлен) |
| cisco-final4/5/6 | 12/0, 12/0, 12/0 | **T3.3 закрыт: 1763/1763, детерминизм 0 расхождений** |
| wave1-cybercamp_art_audit | 0/4 | остановлен (первые отказы того же класса, что wave-2) |
| wave1-edr_av | 2/11 | blocked: стены CEF (контекст, грамматика, codec↔контракт) |
| wave2-paloalto | 0/9 | parser_research: OpenAITimeout, authoring_incomplete, RuntimeError |
| wave2-unix | 2/11 | taxonomy_research ×6, normalization_research ×5; фидбек parser 44 |
| wave2-auditd | 1/6 | maintenance_failed, requirement_readback_required, parser_research |

## 2. Открытые фидбеки (всего 88)

| Стек | Parser | Normalization | Taxonomy |
|---|---|---|---|
| runner-cisco (T3.3/edr_av/wave1) | 6 | 4 | 21 |
| runner-t34 (wave-2) | 46 | 9 | 2 |

## 3. Классификация ошибок

### A. Дефекты движка грамматики/исполнения — блокируют авторинг (новое, wave-2)

1. **Атомы в draft не исполняются**: `execute(SYSLOG_PRI, "134")` с паттерном `\d{1,3}` → `no_match` на
   собственном positive example; атом `[\s\S]+` и даже `.*` не матчат тривиальные входы
   (t34 parser #1, #4, #7, #42). save_draft принимает, validate даёт `composite_mismatch` на атомных узлах.
2. **Dispatch ≠ execute**: dispatch активного релиза возвращает `unknown` для строки, которую
   существующий парсер full-matчит прямым вызовом (t34 #122) — диагноз dispatch уходит в чужой парсер.
3. **Сломанный парсер в активном релизе**: `linux.audit.syscall_identity` опубликован с падающим
   positive example (`ARCH_TOKEN` `[a-z0-9_]+` матчит только `x` из `x86_64`); блокирует валидацию
   релиза для любых новых парсеров (t34 #137).
4. **Альтернация с пустой ветвью никогда не матчится**: `"[^"]*"|[^,]*` → `no_match` на любом входе
   (t34 #82, #84) — блокирует CSV-форматы.

### B. Швы workflow авторинга — блокируют публикацию

5. **Published draft immutable + stale case**: после конкурентной публикации чужого релиза кейс
   остаётся на старом base_release; `published_draft_is_immutable`, повторный save_draft продолжает
   stale draft, rebase-механизма нет (t34 #5, #6, #8, #89, #157 — полный deadlock #157: immutable
   draft + case подставляет его же draft_id + submit требует matching record_schema).
6. **Evidence append-only**: нельзя удалить/поправить evidence у опубликованного парсера; модификация
   опубликованного парсера запрещена, а новый парсер на ту же строку даёт ambiguous dispatch
   (t34 #88, #92).
7. **requirement_readback_required**: гейт требует подтверждения read-back requirement, но тулзы для
   подтверждения у модели нет — валит taxonomy_research (auditd, cisco normalization #10).
8. **normalization_maintenance_failed**: refresh+publish под конкурентными research проигрывает
   гонку (unix, auditd, wave1) — класс P3, поглощается ретраями частично.

### C. Ограничения грамматики — осознанные стены (нужно решение по ядру)

9. `unknown_dependency`: composite не может ссылаться на атомы из того же save_draft (t34 #12, #30).
10. Статический текст в tree DSL запрещён (edr_av).
11. codec↔контракт: `cef` кладёт `TrendMicroDsTenant`, контракт требует `tenant` (t34 #70).

### D. Лимиты контекста research

12. Переполнение: 138590 / 140002 / 145503 / 153865 / **209457** токенов при лимите 138336
    (t34 #14, #19, #45, #50, #77) — управление контекстом на тяжёлых форматах (CEF, auditd).

### E. Модельные ошибки (поведение модели, не системы)

13. `case_submit_required` ×7: модель завершает наблюдение текстом вместо submit (parser #14, #27,
    #108–#120, #153).
14. `tool_execution_failed`: модель передаёт в тулзы JSON-строку/список ключей вместо объекта
    (normalization #1, #3, #4, #14).
15. `invalid_structured_response` ×3, `agent_recursion_limit`, `agent_tool_call_limit`,
    `agent_deadline_exceeded`, `repeated_failed_tool_operation` ×2, `decision_mismatch`,
    `unsupported_transform`, `research_schema_mismatch` (record_schema синхронизация).

### F. Инфраструктура

16. **429 от провайдера** ×8: «уже 12 запросов в работе при потолке 12 одновременных на аккаунт» —
    потолок D-P7 подтверждён текстом; бури при параллельных research.
17. `OpenAITimeoutError`, `authoring_incomplete` (модель честно отвечает decision=unknown) — paloalto
    9 отказов parser_research в основном здесь.

### G. Исправлено в этом цикле (не ошибки больше)

- coverer-маршрутизация runner (cisco-final3, 4 семьи) — фикс `9e8b508`.
- event_hash сравнивал версионные метаданные — фикс `_strip_volatile`.
- перечитывание и валидация factory-снапшота на каждый map — кэш (ускорение ~7×).
- parser_release_mismatch в replay — re-pin + re-prove (самолечение).
- mapping_missing на квиесцентной БД — правило D-P8 (сходящийся авторинг перед replay).

## 4. Что блокирует wave-2 (резюме для решений)

- **Движок (A1–A4)** — без исправления атомы/dispatch в draft-контуре не работают: это первый
  приоритет, воспроизводится минимальными кейсами (тривиальные входы).
- **Workflow (B5–B6)** — конкурентные публикации делают кейсы невосстановимыми; нужен rebase
  черновика на новый активный релиз (или сериализация публикаций).
- **Остальное (C–F)** — либо осознанные стены с решением владельца (C), либо управление контекстом
  (D), либо модельное поведение (E — контрмеры: ужесточение системных промптов/схем, уже
  частично сделано), либо инфраструктурные лимиты (F — волны ≤12 потоков).
