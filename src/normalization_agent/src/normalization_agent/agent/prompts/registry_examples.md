
# Минимальные примеры нормализации

## 1. FieldDefinition и capture mapping
Создай или переиспользуй FieldDefinition, затем свяжи его Rule с capture из parser output contract:
```json
{
  "name": "event_host",
  "description": "Host that produced the event",
  "description_en": "Host that produced the event",
  "type": "string"
}
```
```json
{
  "name": "event_host_from_capture",
  "field": "event_host",
  "source": "capture:$.host"
}
```
Capture source имеет вид `capture:$.field`. `$raw`, bare field names и пути в RAW запрещены: нормализатор читает только captures.

## 2. Transform и source=transform
TransformDefinition описывает контракт и golden-примеры; implementation должен уже быть зарегистрирован кодом:
```json
{
  "name": "lowercase_text",
  "description": "Lowercase a string value",
  "description_en": "Lowercase a string value",
  "input_type": "string",
  "output_type": "string",
  "implementation": "lowercase_v1",
  "positive_examples": [{"input": "Ab", "expected": "ab"}],
  "negative_examples": [{"input": 1, "error": "invalid_field_type:expected=string"}]
}
```
Rule ссылается на имя TransformDefinition, а не на implementation:
```json
{
  "name": "event_host_lowercase",
  "field": "event_host",
  "source": "transform:lowercase_text:$.host"
}
```
Для multi-source computed `sources` отображает logical names на capture JSON Pointers (`$.field`), а transform получает object с этими logical names. Новую implementation не выдумывай: оставь Capability Feedback.

## 3. Parser conditions и normalized contract
`required_when` и `allowed_when` в `parser.record_schema` — условия **parser FieldSpec** над captures: первое делает capture обязательным при выполнении условия, второе разрешает capture только при его выполнении. Не переноси их в NormalizationDefinition или Rule. У normalization profile выход ограничивают `required_fields`/`allowed_fields`, а условия применимости mapping задаёт `Rule.conditions`.

## 4. Parser metadata
Допустимы только `meta:parser_id`, `meta:family` и `meta:parser_release`. Не используй Layers, grammar или описания как metadata source.

## 5. Проверка и verdict
После изменений выполни preview_normalization, затем validate_draft и повторный preview для replay. В accepted NormalizationResponse передавай `state_hash` последнего успешного validate_draft именно текущей work; после нового изменения нужен новый validate_draft. Далее draft сохраняет контроллер, затем наблюдение закрывается submit.

Вердикты наблюдения — только `reuse`, `extend`, `new_profile`, `blocked`; их выводит код из фактов active release и приложенного draft. Не записывай verdict в CaseForm и не путай его с `NormalizationResponse.decision`.
