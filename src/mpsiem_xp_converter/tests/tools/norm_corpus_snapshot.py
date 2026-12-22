"""Снимок перевода корпуса формул нормализации для регрессионной проверки.

Переводит все формулы tests/fixtures/mpsiem_norm_rules.json через публичный
фасад и пишет в JSON статус, текст ошибки и переведённое правило каждой формулы,
а также предупреждения sly о конфликтах грамматики. Два снимка (до и после
правки грамматики) сравниваются обычным diff.

Запуск из корня репозитория:
    .venv/bin/python tests/tools/norm_corpus_snapshot.py tmp/corpus_baseline.json
"""

import contextlib
import io
import json
import re
import sys
from pathlib import Path

CORPUS_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "mpsiem_norm_rules.json"
# адреса объектов в текстах ошибок (repr AST) меняются от запуска к запуску
OBJECT_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <output.json>", file=sys.stderr)
        return 2

    # sly печатает предупреждения о конфликтах при построении парсера, т.е. при импорте
    sly_stderr = io.StringIO()
    with contextlib.redirect_stderr(sly_stderr):
        from mpsiem_xp_converter import NormRuleInput, NormRulesInput, convert_norm_rules

    corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    input_data = NormRulesInput(rules=[
        NormRuleInput(id=str(index), name=item["name"], formula=item["code"])
        for index, item in enumerate(corpus)
    ])
    output = convert_norm_rules(input_data)
    rules_by_id = {rule.uuid: rule.dict() for rule in output.rules}

    snapshot = {
        "sly_warnings": [line for line in sly_stderr.getvalue().splitlines() if line.strip()],
        "appendix": output.appendix,
        "rules": [
            {
                "id": result.id,
                "name": result.name,
                "status": result.status.value,
                "error_message": OBJECT_ADDRESS.sub(" at 0x...", result.error_message or "") or None,
                "rule": rules_by_id.get(result.id),
            }
            for result in output.results
        ],
    }

    output_path = Path(sys.argv[1])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(snapshot['rules'])} rules -> {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
