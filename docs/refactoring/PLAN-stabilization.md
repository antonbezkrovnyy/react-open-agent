# Стабилизация перед продолжением рефакторинга

Статус: **P1.8/D20 и deterministic gates зелёные; Native acceptance blocked: Normalization не закрывает полный bundled contract**.

Причина: серия live runs нашла не отдельные ошибки модели, а повторяющиеся системные классы:
разные доказательства на разных control-flow paths, publication без winning result, потерю identity/context,
self-authored replay вместо runtime acceptance и рассинхрон prompts/DTO/validation. Нельзя продолжать
добавлять механизмы поверх этих дефектов.

## Правила этапа

- Новые live runs и новые абстракции запрещены, пока не зелёные детерминированные P0/P1 gates.
- Текущий diff не коммитится одним коммитом. Срезы малы, независимо проверяемы и относятся к одному владельцу.
- `ok:true`, HTTP 200 и self-authored replay не считаются семантическим успехом.
- Legacy JSON/hash читается, но legacy semantics не получает exemption от новых safety gates.
- Один proof implementation, один lifecycle, один актуальный контракт. Никаких fast-path ослаблений.
- MP остаётся blocked до official SDK и в эту стабилизацию не входит.

## P0. Runtime data integrity

### 1. Factory coverage обязана действовать на live record

- Покрытие distinct normalized values, exact transformed-domain maps и numeric-severity выполняются в
  `apply_factory_mapping`/module application, а не только в `validate_factory_snapshot` на stored evidence.
- `unused_normalized_reasons=None` сохраняет legacy deserialization/hash, но не отменяет runtime/publication safety.
- Regression: новая запись вне stored evidence с uncovered unique value, incomplete domain и reverse severity даёт
  failed mapping и не создаёт archive/Core writes. Legacy hash остаётся прежним, unsafe behavior отклоняется.

### 2. Единое semantic proof на всех путях

- Один чистый helper используется existing-profile resolver, candidate finalizer и final replay.
- Доказательство включает type-strict value, expected type, exact `source_capture` lineage, исходный context и exact
  active release identity. `True == 1` и `1 == 1.0` не считаются совпадением.
- Durable read-back содержит lineage, а не только normalized dict и заявленный release.
- Regressions: same value/wrong capture, wrong type, bool/int, wrong release никогда не дают `succeeded`.

### 3. Finalizer публикует только winning candidate

- `ok:false` researcher result возвращается без publication.
- `result["work"]` и draft snapshot имеют одинаковый content hash; mismatch запрещает publication.
- Post-publish read-back failure сохраняет published identity и не превращается в успешный requirement.
- Regressions: non-ok result, work/draft mismatch, read-back failure; publish count проверяется явно.

### 4. Evidence context и `source_value` не теряются

- `SemanticExample` additively переносит context (reference time, timezone, rollover) и включает его в identity.
- Все producers (Factory tool, Factory discovery, MP discovery) используют одну source/canonical evidence constructor.
- Same RAW с разным context — разные evidence identity и replay с исходным context.
- Regressions сравнивают payload всех producers на эквивалентность; timestamp требует original reference time.

## P1. Contract и lifecycle consistency

### 5. Typed DTO behavior, а не только JSON Schema

- Empty, field-only, profile-only, full bundle и wrong-scope inputs имеют behavioral tests.
- Controller-owned scope не выставляется в edit DTO для последующего overwrite; Parser golden использует свой minimal
  contract, не Normalization `EvidenceCase` и не optional empty list.
- `TRANSFORM_IMPLEMENTATIONS.keys() == TRANSFORM_METADATA.keys()` — закрытый gate.
- Schema checker покрывает вложенные Pydantic fields, `Any`, `Mapping` и unannotated arguments, либо его claims сужаются.

### 6. Prompt/DTO/validator говорят одно и то же

- `unused_normalized_reasons` — только exact same-value/same-type emitted duplicate, без transport/unsupported prose.
- Partial-transform gate требует full direct source, но не объявляется доказательством покрытия всех meaningful
  components; последнее требует externally owned expected-component evidence/semantic acceptance.
- Controller-attached observation не дублируется model-written `negative_input`.

### 7. Durable status и sanitized logs

- Successful semantic requirement завершается succeeded trace, не оставляет исходный failed status.
- Structured logs содержат stable codes/exception types, не provider/model/upstream prose или RAW.
- Injected `provider secret + RAW` не появляется ни в одном structured event.
- Gateway replay failure не делает persistence и оставляет failed durable run.

### 8. Повторный Semantic Exchange обязан быть многораундовым

- Run `289af96a` доказал дефект: первый bundle `device.vendor + cef.envelope.version + device.product` прошёл
  Normalization release 2 и read-back, но второй Taxonomy request `cef.severity.domain + cef.severity.level` не стал
  новым durable requirement. Gateway завершился `requirement_research_failed`, Factory release не опубликован.
- Кодовая причина: первый `factory_semantic_input_required` особым образом создаёт requirement в `entrypoints/api.py`,
  но после upstream resume любой `ok:false` от `research_runner`, включая новый `factory_semantic_input_required`,
  немедленно переводит исходный requirement в `failed` в `services/requirements.py`. Явного лимита «один запрос» нет,
  но текущий автоматический путь фактически завершает только один полноценный раунд.
- Требуемое поведение: именно повторный `factory_semantic_input_required` запускает следующий typed requirement cycle
  со своим immutable capabilities bundle, causal links и тем же `runtime_run_id`; ожидание дополнительного semantic input
  не является failed outcome. Остальные research errors остаются failed: blanket retry и новые статусы запрещены.
- Regression: первый bundle закрывается новым Normalization release, второй bundle — следующим release, затем Taxonomy
  resume публикует Factory только после exact replay/read-back. Проверить оба durable requirements, их causal linkage,
  dedup повторного identical request и сохранение failed для настоящей research/replay ошибки.
- Это отдельный срез от D20: D20 типизирует разницу canonical projection и `allowed_values` declaration, а P1.8 чинит
  многораундовую оркестрацию. Даже правильно типизированный второй request сейчас завершится failed. Reasoning это не чинит.

## Порядок малых коммитов

1. `taxonomy: enforce native coverage on execution` — P0.1 + prompt/schema alignment.
2. `normalization: unify semantic proof and finalization` — P0.2/P0.3/P0.4.
3. `normalization: preserve typed edit behavior` — P1.5/P1.6 + partial-transform/verdict regressions.
4. `runtime: finalize replay and audit state` — P1.7 и Gateway failure coverage.
5. `infra: isolate structured logging topology` — отдельно VictoriaLogs/Vector/provider env.

После каждого коммита — полный owning suite и read-back; после всех — root fast/DB и один fresh Native live с
полным semantic review. Только затем S10, S11, S12 и остальной `PLAN-slices.md`.

## Обязательная финальная матрица

- Runtime uncovered record → failed map, no persistence.
- Legacy `None` reasons → old hash читается, unsafe publication/runtime отклоняется.
- Fast/research/replay → одинаковое exact proof и release identity.
- Non-winning/mismatched candidate → zero publish calls.
- Same RAW/different context → разные evidence identity.
- Factory tool/Factory discovery/MP discovery → одинаковые source/canonical payloads.
- DTO behavioral matrix и actual tool JSON Schema согласованы.
- Successful requirement → succeeded trace; structured events без secret/RAW.
- Root fast/DB зелёные, затем один live с releases, complete event, variant, restart и zero feedback.

## Подтверждённые результаты (2026-12-24)

- Runtime uncovered record и `persist_normalized` отклоняются без archive/Core writes; legacy `None` reasons не даёт
  safety bypass, а negative applicability сохраняет законные non-applicable projections.
- Fast resolver/candidate/replay используют один `prove_capability`: type-strict value, expected type, exact source
  lineage, original context и release identity. `True`/wrong capture/wrong release не проходят.
- Non-winning result и work/draft mismatch дают zero publish calls; read-back failure сохраняет publish identity.
- `SemanticExample` переносит `source_value` и context; Factory tool/Factory discovery/MP discovery используют их,
  same RAW/different context даёт разные requirement identities.
- Typed DTO matrix покрывает empty/field-only/profile-only/full/wrong scope, Parser golden contract и transform keys.
- Successful semantic requirement завершается succeeded trace; structured logs отбрасывают secret/RAW/upstream prose.
- **Normalization 323 passed, Taxonomy 198 fast + 165 DB, Gateway 44, root fast зелёный.** Native live acceptance
  по-прежнему не заявлен и запускается только после малых коммитов и полного semantic review.
