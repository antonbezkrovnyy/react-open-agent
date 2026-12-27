"""check-mp guardrail: MP suites must not depend on native corpora.

Native corpora live in ``test_data/`` (canonical source) and previously in
``src/parser_agent/tests/data``. MP-marked tests use synthetic payloads, so the
MP gate must stay green on a machine without any native corpus.
"""

from __future__ import annotations

from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
MP_MARKER = re.compile(r"pytestmark\s*=\s*pytest\.mark\.mp\b|@pytest\.mark\.mp\b")
CORPUS_REFERENCE = re.compile(r"artifact_cisco_firewall|artifact_edr_av|artifact_paloalto|artifact_juniper|tests.{1,4}data|test_data", re.IGNORECASE)


def main() -> int:
    violations: list[str] = []
    for package in ("parser_agent", "normalization_agent", "taxonomy_agent"):
        tests_root = ROOT / "src" / package / "tests"
        for file in sorted(tests_root.rglob("*.py")):
            text = file.read_text(encoding="utf-8")
            if not MP_MARKER.search(text):
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                if CORPUS_REFERENCE.search(line):
                    violations.append(f"{package}/tests/{file.name}:{lineno}: {line.strip()[:120]}")
    if violations:
        print("MP suites reference native corpora:")
        for violation in violations:
            print(f"  - {violation}")
        return 1
    print("MP suites are corpus-independent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
