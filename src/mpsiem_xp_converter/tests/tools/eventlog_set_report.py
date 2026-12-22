"""Прогон CLI на наборе EVENTLOG-формул и отчёт по результатам.

Набор — каталоги формул MP SIEM (formula.xp + metainfo.yaml), как в tests/fixtures/eventlog.
Скрипт собирает из них вход нормализации (id — ObjectId, name — путь каталога), запускает
`mpsiem-xp-converter dump --type normalization` и пишет в каталог отчёта:

    input.json    вход CLI
    rules.yml     --output
    results.json  --results
    report.md     сводка: success/failure, обращения через точку, подформулы, функции mp_*

Если каталога набора нет или в нём нет formula.xp, прогон пропускается (код возврата 0).

Запуск из корня репозитория:
    make eventlog-report SET=tmp/eventlog_set
    .venv/bin/python tests/tools/eventlog_set_report.py tmp/eventlog_set tmp/eventlog_report
"""

import contextlib
import io
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

with contextlib.redirect_stderr(io.StringIO()):  # предупреждения sly о конфликтах грамматики
    from eventlog_fixtures import load_formula_dirs  # noqa: E402
    from mpsiem_xp_converter.lib.xp_converter import Lexer  # noqa: E402

XML_FORMAT = re.compile(r"^\s*!?XML\s*=", re.MULTILINE)
EVENT_FIELD_ASSIGNMENT = re.compile(r'^\s*\."(\$[^"]+)" = ', re.MULTILINE)
MP_FUNCTION = re.compile(r"\b(mp_[a-z0-9_]+)\(")


def run(set_dir: Path, report_dir: Path) -> Dict:
    rules = load_formula_dirs(set_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    input_path = report_dir / "input.json"
    output_path = report_dir / "rules.yml"
    results_path = report_dir / "results.json"
    input_path.write_text(json.dumps({"rules": [rule.dict() for rule in rules]}, ensure_ascii=False, indent=1),
                          encoding="utf-8")

    subprocess.run(
        [sys.executable, "-m", "mpsiem_xp_converter", "dump", "--type", "normalization",
         "--input", str(input_path), "--output", str(output_path), "--results", str(results_path)],
        check=True, capture_output=True,
    )

    results = json.loads(results_path.read_text(encoding="utf-8"))["results"]
    document = yaml.safe_load(output_path.read_text(encoding="utf-8"))
    yaml_rules = {rule["uuid"]: rule for rule in document["rules"]}
    formulas = {rule.id: rule.formula or "" for rule in rules}

    summary: Dict = {
        "inputs": len(rules),
        "results": len(results),
        "missing_results": sorted(set(formulas) - {result["id"] for result in results}),
        "success": [result["name"] for result in results if result["status"] == "success"],
        "failure": [
            {"name": result["name"], "error_message": result["error_message"],
             "has_xml": bool(XML_FORMAT.search(formulas[result["id"]]))}
            for result in results if result["status"] == "failure"
        ],
        "in_yaml_without_success": sorted(set(yaml_rules) - {r["id"] for r in results if r["status"] == "success"}),
        "dotted_access": [],
        "subformulas": [],
        "mp_functions": {},
    }

    for result in results:
        formula = formulas[result["id"]]
        tokens = _tokens(formula)
        dotted = sorted({value for kind, value in tokens if kind == "ID" and value.startswith("$") and "." in value[1:]})
        fields = sorted({value for kind, value in tokens if kind == "FIELD"})
        rule = yaml_rules.get(result["id"])
        if dotted or fields:
            summary["dotted_access"].append({"name": result["name"], "dotted_variables": dotted, "fields": fields})
        if rule is None:
            continue
        vrl_parts = [rule["rule_info"]["condition"] or "", rule["rule_info"]["body"] or ""]
        if rule["subformulas"]:
            sub_vrl = [d["body"] or "" for descriptions in rule["subformulas"].values() for d in descriptions]
            vrl_parts += sub_vrl
            summary["subformulas"].append({
                "input_name": result["name"],
                "yaml_name": rule["name"],
                "subformulas": {name: [d["grok"]["kind"] for d in ds] for name, ds in rule["subformulas"].items()},
                "event_field_variables": sorted(set(EVENT_FIELD_ASSIGNMENT.findall("\n".join(vrl_parts)))),
            })
        for function in MP_FUNCTION.findall("\n".join(vrl_parts)):
            summary["mp_functions"][function] = summary["mp_functions"].get(function, 0) + 1

    (report_dir / "report.md").write_text(_markdown(summary), encoding="utf-8")
    return summary


def _tokens(formula: str) -> List[tuple]:
    try:
        return [(token.type, token.value) for token in Lexer().tokenize(formula)]
    except Exception:  # формула с XML: лексер отказывает, обращения в ней не ищем
        return []


def _markdown(summary: Dict) -> str:
    lines = [
        "# Прогон набора EVENTLOG-формул",
        "",
        f"- формул на входе: {summary['inputs']}, результатов: {summary['results']}",
        f"- формулы без результата: {summary['missing_results'] or 'нет'}",
        f"- success: {len(summary['success'])}, failure: {len(summary['failure'])}",
        f"- в YAML без success: {summary['in_yaml_without_success'] or 'нет'}",
        "",
        "## Failure",
        "",
    ]
    lines += [f"- `{f['name']}` — {f['error_message']} (XML в формуле: {'да' if f['has_xml'] else 'НЕТ'})"
              for f in summary["failure"]] or ["- нет"]
    lines += ["", "## Обращения через точку и `[…].поле`", ""]
    lines += [f"- `{d['name']}`: переменные {d['dotted_variables']}, поля после выражения {d['fields']}"
              for d in summary["dotted_access"]] or ["- нет"]
    lines += ["", "## Формулы с подформулами (в YAML)", ""]
    for s in summary["subformulas"]:
        lines.append(f"- `{s['input_name']}` → name в YAML `{s['yaml_name']}`; подформулы {s['subformulas']}; "
                     f"`$`-переменные, записанные в поля события: {s['event_field_variables'] or 'нет'}")
    if not summary["subformulas"]:
        lines.append("- нет")
    lines += ["", "## Функции mp_* в VRL (число вызовов)", ""]
    lines += [f"- `{name}`: {count}" for name, count in sorted(summary["mp_functions"].items())]
    return "\n".join(lines) + "\n"


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print(f"usage: {sys.argv[0]} <set_dir> [report_dir]", file=sys.stderr)
        return 2
    set_dir = Path(sys.argv[1])
    report_dir = Path(sys.argv[2]) if len(sys.argv) == 3 else Path("tmp/eventlog_report")
    if not set_dir.is_dir() or not any(set_dir.rglob("formula.xp")):
        print(f"skip: no formula.xp under {set_dir}")
        return 0

    summary = run(set_dir, report_dir)
    print(f"{summary['inputs']} formulas: {len(summary['success'])} success, {len(summary['failure'])} failure"
          f" -> {report_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
