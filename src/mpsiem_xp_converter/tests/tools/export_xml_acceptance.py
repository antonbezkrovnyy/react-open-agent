"""Regenerate Rust consumer fixtures with this checkout's public converter facade.

Run from the converter root: python tests/tools/export_xml_acceptance.py OUTPUT_DIR
The MP inputs/answers are immutable; this script never rewrites them.
"""
import hashlib
import json
from pathlib import Path
import sys

import yaml

from mpsiem_xp_converter import (
    ConversionStatus, NormRuleInput, NormRulesInput,
    convert_norm_rules, dump_norm_rules_to_string,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "xml"


def convert(formulas):
    output = convert_norm_rules(NormRulesInput(rules=formulas))
    assert all(row.status == ConversionStatus.SUCCESS for row in output.results), output.results
    return yaml.safe_load(dump_norm_rules_to_string(output))


def export(output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    inputs, cases = [], []
    for folder in sorted(FIXTURES.glob("4*")):
        meta = yaml.safe_load((folder / "metainfo.yaml").read_text(encoding="utf-8-sig"))
        inputs.append(NormRuleInput(id=meta["ObjectId"], name=folder.name,
                                   formula=(folder / "formula.xp").read_text(encoding="utf-8-sig")))
        for raw in sorted((folder / "tests").glob("raw_*.txt")):
            norm = raw.with_name(raw.name.replace("raw_", "norm_").replace(".txt", ".js"))
            cases.append({"name": folder.name + "/" + raw.name,
                          "raw": raw.read_text(encoding="utf-8-sig"),
                          "expected": {key.replace(".", "_"): value
                                       for key, value in json.loads(norm.read_text()).items()}})
    rules = convert(inputs)
    (output_dir / "rules.yml").write_text(yaml.safe_dump(rules, allow_unicode=True, sort_keys=False))
    (output_dir / "corpus.json").write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n")
    scopes = []
    for row in json.loads((FIXTURES / "native.json").read_text()):
        if row["compile_rc"] != 0:
            continue
        scopes.append({"name": row["batch"] + "/" + row["name"],
                       "rules": convert([NormRuleInput(id="scope", name=row["name"], formula=row["source"]) ]),
                       "raw": row["raw"], "mime": "XML" if row["mime"] == "text/xml" else "JSON",
                       "expected": row.get("observed")})
    (output_dir / "scope.json").write_text(json.dumps(scopes, ensure_ascii=False, indent=2) + "\n")
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    base = Path(__file__).resolve().parents[2]
    translator = base / "src/mpsiem_xp_converter/lib/xp_converter"
    manifest["converter_sources"] = {str(p.relative_to(base)): hashlib.sha256(p.read_bytes()).hexdigest()
                                      for p in sorted(translator.glob("*.py"))}
    manifest["generator_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    manifest["generated"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in sorted(output_dir.iterdir()) if p.name in ("rules.yml", "corpus.json", "scope.json")}
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return len(inputs), len(cases), len(scopes)


if __name__ == "__main__":
    print(export(Path(sys.argv[1])))
