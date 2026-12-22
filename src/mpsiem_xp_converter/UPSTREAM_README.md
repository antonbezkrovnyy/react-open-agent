# mpsiem-xp-converter

Conversion of MaxPatrol SIEM normalization and correlation rules to VRL and the YAML formats consumed by Saturn.

It can be used as a Python library through its public facade:

```python
from mpsiem_xp_converter import (
    CorrRulesInput,
    NormRulesInput,
    convert_corr_rules,
    convert_norm_rules,
    dump_corr_rules,
    dump_norm_rules,
)

norm_data = convert_norm_rules(NormRulesInput(rules=[...]))
dump_norm_rules(norm_data, "normalization.yml")

corr_data = convert_corr_rules(CorrRulesInput(macros=[...], tables=[...], rules=[...]))
dump_corr_rules(corr_data, "correlation.yml")
```

The parsers and translators under `mpsiem_xp_converter.lib` are internal
implementation details and are not part of the supported API.

## CLI



### Virtual environment

One-time setup:

```bash
cd /path/to/mpsiem_xp_converter
make setup
source .venv/bin/activate
```

Run the converter:

```bash
mpsiem-xp-converter dump \
  --type normalization \
  --input ./tests/fixtures/_inputs/input_normalization.json \
  --output ./tmp/result.yml \
  --results ./tmp/results.json
```

Equivalent:

```bash
python -m mpsiem_xp_converter dump \
  --type normalization \
  --input ./tests/fixtures/_inputs/input_normalization.json \
  --output ./tmp/result.yml \
  --results ./tmp/results.json
```

Without activating the venv:

```bash
.venv/bin/mpsiem-xp-converter dump --type normalization --input rules.json --output rules.yml
```

Correlation example:

```bash
mpsiem-xp-converter dump \
  --type correlation \
  --input rules.json \
  --output rules.yml \
  --results results.json
```



### Docker Compose

Build and start a long-running container:

```bash
cd /path/to/mpsiem_xp_converter
make docker-build
make docker-up
```

Run the converter inside the container (repo is mounted at `/work`):

```bash
docker exec mpsiem-xp-converter mpsiem-xp-converter dump \
  --type normalization \
  --input ./tests/fixtures/_inputs/input_normalization.json \
  --output ./tmp/result.yml \
  --results ./tmp/results.json
```

Other useful commands:

```bash
make docker-shell   # interactive shell in the container
make docker-down    # stop and remove the container
```

One-shot run without a persistent container:

```bash
docker compose run --rm mpsiem_xp_converter mpsiem-xp-converter dump \
  --type normalization \
  --input ./rules.json \
  --output ./tmp/result.yml
```



## Input JSON format

Input files are JSON exports from MaxPatrol SIEM. Extra fields from the export
(`folder_path`, `compilation_status`, `deployment_status`, and so on) are ignored.

### Normalization (`--type normalization`)

Top-level object with a `rules` array:

```json
{
  "rules": [
    {
      "id": "76754620-3925-4074-8fb7-9261b364d923",
      "name": "appendix.xp",
      "formula": "# Appendix to all XP formulas\n..."
    },
    {
      "id": "f6afc488-7848-440e-8c65-761c4a513f75",
      "name": "Response",
      "formula": "!TEXT = '...'\n\nif $direction == \"Snd\" then\n..."
    }
  ]
}
```


| Field             | Required | Description                                                                                    |
| ----------------- | -------- | ---------------------------------------------------------------------------------------------- |
| `rules`           | yes      | List of normalization rules                                                                    |
| `rules[].id`      | no       | Rule identifier from MP SIEM                                                                   |
| `rules[].name`    | yes      | Rule name; a rule named `appendix.xp` is treated as the shared appendix                        |
| `rules[].formula` | no       | XP normalization formula text; empty or missing means the rule failed to download from MP SIEM |


Each formula and each `subformula` in it has one format string (`<FORMAT> = '<pattern>'`):

| Format string | Notes                                                                                     |
| ------------- | ----------------------------------------------------------------------------------------- |
| `TEXT`        | Also with the `!` prefix                                                                  |
| `JSON`        | Also with the `!` prefix                                                                  |
| `TABULAR`     | Also with the `!` prefix                                                                  |
| `EVENTLOG`    | Windows event log; see [EVENTLOG formulas](#eventlog-formulas)                            |
| `XML`, `!XML` | Structured XML; see [XML formulas](#xml-formulas) |

Each subformula uses its own format. An unsupported or malformed XML access fails
its whole parent rule; other input rules are converted as usual.

In every format, root variable access `$["root"]` requires a string literal
directly inside the brackets. `$[+"root"]`, `$[("root")]` and `$[$key]` are syntax
errors. Indices after a variable name still accept expressions: `$root[+0]`,
`$root[$key]` and `$["root"][+0]` are valid.

Ordinary Index uses `mp_get(base, path)` in all five formats, including COND,
subformulas and appendix. For example, `$data["child"][-1]` becomes
`mp_get(."$data", ["child", mp_uminus(1)])`; locals and function results use the
same getter. Negative indices, bool/null selectors and incompatible base types
return null. Direct indexing of literals (including arrays) and parenthesized
expressions is a syntax error: `"abc"[0]`, `["a"][0]` and `($v)[0]` fail.
Assign the value to a variable first, or index a function result directly.
`$["name"]` always reads the event key `."$name"`, even beside a same-name local.
The runtime must support `mp_get` before publishing these YAML rules.
The saved native syntax matrix is in `tests/fixtures/normalization_rules/index_syntax.json`.
`PYTHONPATH=src:tests:tests/tools python tests/tools/export_index_acceptance.py OUTPUT_DIR`
exports ordinary Index cases for runtime checks, including values before field casts.

Unary minus and `not` preserve their source order and repetition in every format,
including conditions, subformulas and appendix. For example, `not -$v` emits
`mp_not(mp_uminus(."$v"))`, while `-not $v` emits `mp_uminus(mp_not(."$v"))`.

#### XML formulas

`XML` and `!XML` emit `grok.kind: XML`. The first component of the pattern binds
an XML variable: `Task.Actions` binds `$Task`; an empty pattern binds none.
For that variable the converter removes static `[0]` and adds terminal `["!"]`
to static element access. It emits `mp_xml_get` for these explicit paths:
`$Task["Actions"]["Exec"]["Command"][0]` becomes
`mp_xml_get(."$Task", ["Actions","Exec","Command","!"])`.
Dynamic access preserves the node; saved variables and function results use
ordinary `mp_get` without implicit first-list-item access. `$Task.Actions` is a
literal variable name, not a path. XML variables stay in the event namespace.
Literal indexing fails in the common parser; invalid structured patterns fail
with a Russian XML explanation. Attribute keys use quoted strings (`["@type"]`),
and repeated elements use numeric selectors (`[0]`, `[1]`, ...). Unquoted
`[@type]` and `[@1]` are rejected by both this converter and KBT 28.0.659.
Alternative static dictionary paths use `/`. For an XML-bound `$root`,
`$root/child/1/@type` is equivalent to `$root["child"][1]["@type"]`.
A slash path starts at a named variable or field;
each segment is an ASCII name (optionally prefixed by `@`) or an unsigned i64
integer. Dots stay inside one key (`/a.b`), leading zeros do not change an index.
Exact XP keywords are rejected as bare keys (`/true`, `/and`); null and boolean
keywords are case-insensitive (`/NULL` is rejected). `/true.child`,
`/anderson` and `/@true` remain keys. Whitespace and comments may follow `/`.

Numeric bracket suffixes inside a slash path are allowed:
`$root/item[1][0]/leaf`. String/dynamic/expression brackets after slash are
rejected, as are ordinary brackets before slash (`$root["item"]/1`), root
brackets, function results, literals and parenthesized slash bases. Use an
entirely bracketed path for dynamic or arbitrary keys. `/-1`, `/+1`, `/1.0`,
`/!`, `//` and trailing `/` are rejected. Slash is access, not division.

The same syntax works in ordinary values in all five formats, COND, nested
expressions, subformulas and appendix. Slash uses `mp_xml_get` even for ordinary
values: a string key on an array reads its first object. Thus `$v/rows/k` can
return the first object's `k`, while `$v["rows"]["k"]` uses `mp_get` and returns
null. Slash alone does not remove zero indices or add `!`; those additional
transformations still depend on XML binding. The format pattern itself uses dots (`root.child`);
slash-separated format patterns remain unsupported. Saved native syntax and
outputs are in `tests/fixtures/normalization_rules/xml_slash_syntax.json` and
`xml_slash_audit.json` in the same directory;
`PYTHONPATH=src:tests:tests/tools python tests/tools/export_xml_slash_acceptance.py OUTPUT_DIR`
exports fresh slash YAML and native expected events for runtime checks.

The [bounded XML matrix](tests/tools/README.xml-access-matrix.md) adds exhaustive
selector combinations over a fixed domain, with frozen native answers and a
fresh-YAML consumer checker. It also records two current mpsiem appendix lifecycle
differences: parsed `$root` is removed before appendix, while `$` variables created
by appendix remain in output.

The Saturn runtime must support kind `XML`, `mp_xml_get` and `mp_get` before this
converter's XML YAML is published. No automatic runtime or Venus submodule update
is performed. Original 4698/4702 fixtures and native answers are under
`tests/fixtures/xml`; `tests/tools/export_xml_acceptance.py OUTPUT_DIR` regenerates
the YAML and cases consumed by the Rust integration tests.

Example fixture: `tests/fixtures/_inputs/input_normalization.json`

#### EVENTLOG formulas

The rule gets `grok.kind: EVENTLOG` and the format string as `grok.pattern` unchanged
(`EventID="4688"`, `EventID.text="1644"`); the rest of the rule is translated exactly as for `JSON`.
As in MP SIEM, a path into an event value uses brackets or the static slash syntax
described above; a dot is part of the variable name:

| XP                                    | VRL                                                  |
| ------------------------------------- | ---------------------------------------------------- |
| `$Channel`                            | `."$Channel"`                                        |
| `$Provider["Name"]`                   | `mp_get(."$Provider", ["Name"])`                     |
| `$UserData["LogFileCleared"]["Name"]` | `mp_get(."$UserData", ["LogFileCleared", "Name"])`   |
| `$Data[16]`                           | `mp_get(."$Data", [16])`                             |
| `$Provider.Name`                      | `."$Provider.Name"` — one key, absent from the event |

Temporary variables (`$kv = ...`) stay VRL locals (`vrl_tmp_kv`), as in other formula types.

In every formula type a field after an expression — `$a["b"].c`, `lower($a).c`, `.c` at the start
of a line — is not supported, as MP SIEM does not compile it: the formula gets `status: failure` with
`Возникла ошибка при конвертации правила: Неподдерживаемое обращение к полю через точку '.c' в строке 2; используйте ключ в скобках: ["c"]`
(the line is counted from the first line of the formula).

### Correlation (`--type correlation`)

Top-level object with `macros`, `tables`, and `rules`:

```json
{
  "macros": [
    {
      "id": "76f5248f-d67c-43c7-bf0a-4d4f1561a959",
      "name": "AccountCreated",
      "formula": "filter AccountCreated() {\n    category.generic == \"Account\"\n    ...\n}\n",
      "arguments": []
    },
    {
      "id": "8e016bc1-5ec8-456b-aaf5-c39b69093957",
      "name": "ComputerAccount_Windows",
      "formula": "filter ComputerAccount_Windows(string $name) {\n    ...\n}\n",
      "arguments": [
        {
          "index": 0,
          "name": "name",
          "type": "string",
          "default_value": null
        }
      ]
    }
  ],
  "tables": [
    {
      "id": "a1b2c3d4-...",
      "name": "Log_Names",
      "rows": [
        { "name": "SECURITY" },
        { "name": "SYSTEM" }
      ],
      "fill_type": "",
      "regex_columns": []
    }
  ],
  "rules": [
    {
      "id": "fe76e517-be20-4b12-b49f-ba4ab337ec35",
      "name": "Execute_Malicious_Powershell_Cmdlet",
      "formula": "query CheckCmdlet($commandline) from Malicious_Powershell_Cmdlets {\n    ...\n}\n\nevent Run_Malicious_Cmdlet_In_Powershell_Pipeline:\n    filter { ... }\n\nrule Execute_Malicious_Powershell_Cmdlet: ...\n"
    }
  ]
}
```


| Field                    | Required | Description                                                              |
| ------------------------ | -------- | ------------------------------------------------------------------------ |
| `macros`                 | no       | Reusable filter macros referenced as `filter::MacroName(...)`            |
| `macros[].name`          | no       | Macro name                                                               |
| `macros[].formula`       | no       | Macro body (`filter Name(...) { ... }`)                                  |
| `macros[].arguments`     | no       | Macro parameters (`index`, `name`, `type`, `default_value`)              |
| `tables`                 | no       | Lookup tables referenced in `query ... from TableName`                   |
| `tables[].name`          | yes      | Table name                                                               |
| `tables[].rows`          | no       | Table rows (column names depend on the table schema)                     |
| `tables[].regex_columns` | no       | Column names used as regex patterns                                      |
| `rules`                  | no       | Correlation rules to convert                                             |
| `rules[].id`             | no       | Rule identifier from MP SIEM                                             |
| `rules[].name`           | yes      | Correlation rule name                                                    |
| `rules[].formula`        | no       | Full correlation rule text (`query`, `event`, `rule`, `emit`, and so on) |


Example fixture: `tests/fixtures/_inputs/input_correlation.json`

## Output format (`--output`)



### Normalization

YAML document (with `---` / `...` markers) with two top-level keys:

```yaml
---
appendix: |
  ...converted VRL for appendix.xp...
rules:
- name: 4688_A_new_process_has_been_created
  uuid: "PT-NF-1841"
  subformulas: null
  rule_info:
    grok:
      kind: EVENTLOG
      pattern: "EventID=\"4688\""
    condition: "mp_and(mp_eq(mp_lower(.\"$Channel\"), \"security\"), mp_eq(mp_get(.\"$Provider\", [\"Name\"]), \"Microsoft-Windows-Security-Auditing\"))"
    body: |
      ."subject" = "account";
      ...converted VRL...
- name: 1644_ldap_query
  uuid: "PT-NF-2110"
  subformulas:
    ip_port:
    - grok:
        kind: TEXT
        pattern: "{src.ip=IPV4}:{src.port=NUMBER}"
      condition: null
      body: null
  rule_info:
    ...
...
```

Assignments in rule bodies, subformulas and the appendix cast values to Number, IP, MAC, DateTime, or String according to the destination field. For IP fields, `src.ip = $src` emits `."src_ip" = mp_ipaddr(."$src")`. An invalid address gives `null` immediately, so the next instruction can store the input as a hostname. A literal `null` and the results of one-argument `ipaddr`, `ipv4` and `ipv6` calls can be assigned directly. Deploy Saturn with `mp_ipaddr` before publishing these rules. Bool fields and XP variables keep the value of the right-hand side during rule execution.

The converter emits a plain assignment for a matching literal or an explicit matching conversion. For example, `action = "terminate"` emits `."action" = "terminate"`, and `msgid = string($value)` emits `."msgid" = mp_string(."$value")`. A string literal containing `{{` keeps its field cast because a VRL template can evaluate to another type.

String and enum fields also accept the result of `lower(x)`, `upper(x)`, `strip(x, prefix, suffix)`, `substr(x, pos, len)` and either form of `join` directly. For example, `reason = lower($v)` emits `."reason" = mp_lower(."$v")`. In the shared appendix, Saturn has already normalized ordinary fields. When the block preserves their types, a String field can also copy a String, IP or MAC field directly or take the first non-null value from a `coalesce` of those fields.

- `appendix` — shared VRL block from the `appendix.xp` rule, or `null`
- `rules` — successfully converted normalization rules; rules with conversion failures are not included
- `rules[].name`, `rules[].uuid` — rule name and `id` from the input
- `rules[].subformulas` — `null`, or subformula name → list of descriptions (`grok`, `condition`, `body`)
  in formula order; each subformula is translated by the rules of its own format string
- `rules[].rule_info.grok` — `kind` (`TEXT`, `JSON`, `TABULAR`, `EVENTLOG`, `XML`) and `pattern` (the format string)
- `rules[].rule_info.condition` — VRL from `COND`, or `null`
- `rules[].rule_info.body` — VRL body

Generated VRL calls `mp_*` helper functions that are implemented in Saturn.



### Correlation

YAML with two top-level keys:

```yaml
tables:
  Log_Names:
    rows:
      - name: SECURITY
    regex_columns: []
body: |
  ...converted VRL for all successfully converted correlation rules...
```

- `tables` — lookup tables passed through from the input
- `body` — combined VRL for all successfully converted rule filters



## Conversion report (`--results`)

`--results` is optional. It writes a per-rule conversion report separate from
the main YAML output. Format is chosen from the file suffix:

- `.yml` / `.yaml` → YAML
- anything else (including `.json`) → JSON

Only conversion status is written to `--results`; converted rule bodies are in
`--output`.

### Normalization results

```json
{
  "results": [
    {
      "id": "76754620-3925-4074-8fb7-9261b364d923",
      "name": "appendix.xp",
      "status": "success",
      "error_message": null
    },
    {
      "id": "00000000-0000-0000-0000-000000000000",
      "name": "broken_rule",
      "status": "failure",
      "error_message": "Возникла ошибка при конвертации правила: ..."
    }
  ]
}
```


| Field                     | Description                                               |
| ------------------------- | --------------------------------------------------------- |
| `results[].id`            | Rule identifier                                           |
| `results[].name`          | Rule name                                                 |
| `results[].status`        | `"success"` or `"failure"`                                |
| `results[].error_message` | Error text when `status` is `"failure"`, otherwise `null` |


There is one result entry per input rule.

### Correlation results

```json
{
  "results": [
    {
      "id": "fe76e517-be20-4b12-b49f-ba4ab337ec35",
      "name": "Execute_Malicious_Powershell_Cmdlet",
      "status": "success",
      "error_message": null,
      "filters": [
        {
          "id": "fe76e517-be20-4b12-b49f-ba4ab337ec35",
          "name": "Execute_Malicious_Powershell_Cmdlet event: Run_Malicious_Cmdlet_In_Powershell_Pipeline",
          "status": "success",
          "error_message": null
        },
        {
          "id": "fe76e517-be20-4b12-b49f-ba4ab337ec35",
          "name": "Execute_Malicious_Powershell_Cmdlet event: Run_Malicious_Cmdlet_In_Powershell_Command",
          "status": "failure",
          "error_message": "Возникла ошибка при конвертации правила ..."
        }
      ]
    }
  ]
}
```


| Field                               | Description                                                                     |
| ----------------------------------- | ------------------------------------------------------------------------------- |
| `results[].status`                  | `"failure"` if any filter in the rule failed, otherwise `"success"`             |
| `results[].error_message`           | Combined error messages from failed filters, or `null`                          |
| `results[].filters`                 | One entry per `filter { ... }` block found in the rule                          |
| `results[].filters[].name`          | Filter name; includes the event name when present (`RuleName event: EventName`) |
| `results[].filters[].status`        | `"success"` or `"failure"` for that filter                                      |
| `results[].filters[].error_message` | Error text for a failed filter, otherwise `null`                                |


There is one result entry per input correlation rule. Successfully converted
filters are included in `--output`; failed filters are reported only in
`--results`.
