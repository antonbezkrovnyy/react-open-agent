# Live preflight для Native authoring

Статус: **P0/P1 `PLAN-stabilization.md` доказаны; Native live acceptance ожидает следующего run, 2026-12-24**.

Этот список создан после серии разных live failures. Новый live запускается только когда все пункты ниже
проверены кодом и тестами, а не только предыдущий assert исправлен.

## 1. Research controllers и durable identity

- [x] Parser `/v1/research` и requirements идут через `AuthoringParser`.
- [x] Taxonomy Native/MP идут через `AuthoringNativeTaxonomy` / `AuthoringMpTaxonomy`.
- [x] Normalization `/v1/research` и transformation используют `AuthoringNormalization`.
- [x] `start_research` до LLM; реальный `research_id` в trajectory/result.
- [x] `finish_research` на каждом исходе; `fail_research` на exception; submitted case получает attach.
- [x] Finalizer выполняется до `finish_research`, поэтому статус research совпадает с фактическим replay.

## 2. Candidate и publication gates

- [x] `allow_publish=False` для semantic transformation requirements.
- [x] Candidate строится из `result["work"]`; каждая capability доказывается candidate replay до publish.
- [x] Finalizer сохраняет `draft/case/work`; field identity проверяется по value + type + exact `source_capture` lineage.
- [x] Semantic input принимает unused или normalized-lineage capture и `expected_value` для канонической проекции;
  `source_value` независимо доказывает capture и используется в Parser golden tests.
- [x] Synonym duplicates отклоняются; ошибочный local request отменяется `cancel_factory_semantic_input` до durable creation.
- [x] Missing capability даёт failed requirement, а не частичный release.
- [x] Publish и active read-back разделены; Gateway повторно читает release после internal requirement.
- [x] Failed registry validation выводит `blocked`, а не `extend/new_profile`; code/model decision не конфликтуют.
- [x] Distinct normalized value нельзя скрыть prose `unused_normalized_reasons`; unused только при exact duplicate
  того же значения и типа в другом emitted normalized-поле.
- [x] Normalization unused-capture reasons не являются semantic verdict: Factory просматривает каждый unused capture
  и запрашивает meaningful values через typed semantic input.
- [x] Factory `value_map` покрывает весь declared transformed `allowed_values`; missing/mismatched domain блокируется.
  Числовой Core severity nondecreasing; optional domain сериализуется additively без изменения legacy hash.
- [x] Compound captures раскладываются registered transforms; passthrough не доказывает покрытие компонентов.
- [x] `source_coverage=partial` не считается полным покрытием: полный source имеет отдельный direct-capture lineage;
  иначе `normalization_partial_capture_unpreserved` блокирует replay/publication.

## 3. Model-facing tool contracts

- [x] Closed nested arguments typed Pydantic; provider-facing schema проверяется через `convert_to_openai_tool`.
- [x] Plain dict только для задокументированного open-form (`checks/check-tool-schema-visibility.py`).
- [x] Validation responses содержат actionable recovery и `valid_example` для сложных Factory contracts.
- [x] Registered transforms отдают executable positive/negative examples с точными error codes; prompt examples сами
  проходят execution regression, модель не угадывает negative contract.
- [x] `preview_factory` возвращает явный `error/recovery`.
- [x] Event-type alias требует replay через alias; canonical constant его не доказывает.
- [x] Python binding TypeError у case tools — `invalid_tool_arguments`, не `tool_execution_failed`.

## 4. Runtime, replay, persistence и errors

- [x] Gateway делает полный `replay_only` после internal requirement до response/persist.
- [x] Factory persistence сравнивает actual normalization release, не исходный payload.
- [x] Restart replay не требует LLM; authoring=never не создаёт cases/drafts/releases.
- [x] Python exception наружу возвращается sanitized `exception_type`, без provider secret/raw message.
- [x] Structured Normalization events содержат runtime/requirement IDs, не RAW; Vector → VictoriaLogs работает и
  изолирует Compose project.
- [x] Smoke требует `normalization_research` и `taxonomy_research`, releases, replay и zero open feedback.

## Доказательства перед следующим live

- Normalization **323 passed**, включая 21 API tests и source/canonical regressions.
- Taxonomy **198 fast + 165 DB**, включая closed-domain, canonical-input, request-cancellation и legacy read-back regressions.
- Gateway **44**, включая internal-requirement replay failure без persistence.
- Root fast полностью зелёный, включая schema visibility checker.

## Оставшиеся live-only проверки

1. Модель реально создаёт валидный candidate и не теряет compound/semantic values.
2. Requirement research публикуется только после replay, research records существуют и завершены.
3. Compatible variant и restart не используют LLM и не содержат stale constants.
4. Persistence, complete event search и zero open feedback подтверждаются фактическим run.

Если любой пункт падает, сначала разбирается конкретный trace. Новый retry не делается до regression на класс
проблемы и повторного preflight.
