
# Минимальные примеры

## 1. Reuse и проверка parser
```json
inspect(raw="<полная RAW>")
execute(raw="<полная RAW>", parser_id="cisco.106023.icmp.asa_host")
execute(raw="<полная RAW>")
```
Последний вызов делает observation dispatch на active release. Не объявляй reuse без covered/execute.

## 2. Literal, Atom, Composite
```json
{
  "name": "DENY",
  "values": ["Deny"],
  "negative_examples": ["Permit"],
  "description": "ACL deny verb"
}
```
```json
{
  "name": "UINT",
  "pattern": "\\d+",
  "positive_examples": ["0", "188"],
  "negative_examples": ["x", "-1"],
  "description": "Non-negative decimal integer"
}
```
```json
{
  "name": "DENY_ACTION",
  "pattern": "%{DENY:action}",
  "positive_examples": ["Deny"],
  "negative_examples": ["Permit"],
  "description": "Captured ACL action"
}
```
`DENY_ACTION` создаёт capture `action`. Не пиши `pattern="Deny"` в Composite и не помещай `%{DENY}` в Atom.

## 3. Компоненты → parser
Сначала сохрани компоненты:
```json
save_draft(
  case_id="<case_id>",
  literals=[{"name":"DENY","values":["Deny"],"negative_examples":["Permit"],"description":"ACL deny verb"}],
  composites=[{"name":"DENY_ACTION","pattern":"%{DENY:action}","positive_examples":["Deny"],"negative_examples":["Permit"],"description":"Captured ACL action"}],
  family_descriptions={"example.acl":"Example ACL events"}
)
```
Затем parser отдельным вызовом:
```json
save_draft(
  case_id="<case_id>",
  parsers=[{
    "parser_id":"example.acl.deny",
    "family":"example.acl",
    "description":"Example ACL deny line",
    "layers":[{"id":"line","kind":"pattern","composite":"DENY_ACTION","source":"$raw","mode":"fullmatch"}],
    "applicability":[],
    "required_fields":["action"],
    "record_schema":[{
      "name":"action","source":"$raw.action","required":true,"category":"dynamic",
      "type":"string","description":"ACL action"
    }],
    "evidence":[{"raw":"Deny","expected":{}}],
    "negative_evidence":["Permit"]
  }]
)
```
`family` — префикс `parser_id`. У parser один `$raw` root. Пустой `expected` дополняет код.

## 4. PatternLayer, SourceRef и CodecLayer
```json
[
  {"id":"envelope","kind":"pattern","composite":"SYSLOG_ENVELOPE","source":"$raw","mode":"fullmatch"},
  {
    "id":"payload",
    "kind":"codec",
    "codec":"json",
    "source":{"layer":"envelope","path":"/body"},
    "mode":"fullmatch",
    "params":{}
  }
]
```
`path="/body"` — JSON Pointer в `LayerResult.fields` слоя `envelope`, не ResearchReport.path и не capture regex.

Допустимые codec: `json`, `csv`, `kv`, `cef`. Не создавай codec только ради простого regex.

## 5. Static field и applicability
```json
{
  "name":"msg_id",
  "source":"$raw.msg_id",
  "required":true,
  "category":"static",
  "type":"string",
  "value":"106023",
  "description":"ASA message id"
}
```
Composite обязан создать этот capture:
```text
%{MSG_ID_106023:msg_id}
```
Applicability используй только для captures:
```json
{"field":"app","equals":"ASA"}
```
Если `app` не захвачен, убери условие или добавь `%{ASA_APP:app}`.

## 6. Case workflow
```json
preview_draft(case_id="<case_id>", composites=[...], scope="components")
save_draft(case_id="<case_id>", composites=[...])
validate_draft(case_id="<case_id>", scope="components")
validate_draft(case_id="<case_id>", scope="release")
publish_draft(case_id="<case_id>")
execute(raw="<полная RAW>")
set_case(case_id="<case_id>", log_description="Observed format", reason="Evidence-based reason", report={...})
submit(case_id="<case_id>")
```
`case_id` продолжает последний draft автоматически. Не переиспользуй опубликованный draft.

Удаление ошибочно созданного нового компонента:
```json
remove_components(case_id="<case_id>", literals=["TEMP_LITERAL"])
remove_components(case_id="<case_id>", prune_unused=true)
```

## 7. ResearchReport и ошибки
```json
{
  "structure":[{"path":"$raw.pri","format":"decimal PRI 0..191","confidence":"observed"}],
  "record_schema":[{"name":"pri","source":"$raw.pri","required":true,"category":"dynamic","type":"integer","description":"Syslog PRI"}]
}
```
`structure.path` и `record_schema.source` совпадают как строки: `$raw.pri`, не `pri`.

При ошибке читай `error`, `failure` и `recovery`. Исправь аргументы или последний failed component, затем продолжи с актуального draft. Полный trace запрашивай только так:
```json
validate_draft(case_id="<case_id>", scope="release", detail="full")
```
