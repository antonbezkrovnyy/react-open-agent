"""Native composition roots must not load mp_siem_sdk — verified with blocked import.

AST-сканер границ не видит транзитивные цепочки; этот тест в свежем интерпретаторе
ставит meta_path-блокировку на ``mp_siem_sdk`` и импортирует все native-входы
(включая agent loop и dream/analysis контуры). Любая module-level цепочка к SDK
упадёт с ImportError и тест провалится.
"""

import os
import subprocess
import sys

NATIVE_MODULES = (
    "taxonomy_agent.entrypoints.api",
    "taxonomy_agent.entrypoints.cli",
    "taxonomy_agent.entrypoints.ingest",
    "taxonomy_agent.entrypoints.dream_runner",
    "taxonomy_agent.agent.loop",
    "taxonomy_agent.services.authoring",
    "taxonomy_agent.services.dream",
    "taxonomy_agent.services.analysis",
    "taxonomy_agent.services.ingestion",
    "taxonomy_agent.services.factory",
)

SCRIPT = """
import sys

class _BlockMpSdk:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "mp_siem_sdk" or fullname.startswith("mp_siem_sdk."):
            raise ImportError(f"{fullname} is blocked for the native independence check")
        return None

sys.meta_path.insert(0, _BlockMpSdk())

MODULES = %(modules)r
for name in MODULES:
    __import__(name)

assert "mp_siem_sdk" not in sys.modules, "native imports loaded the MP SDK"
print("native imports ok")
""" % {"modules": list(NATIVE_MODULES)}


def test_native_entrypoints_do_not_load_mp_sdk(tmp_path):
    env = dict(os.environ)
    env.update({
        "TAXONOMY_MODE": "factory",
        "TAXONOMY_TARGET_MODE": "native",
        "TAXONOMY_DATABASE_URL": "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test",
        "PARSER_DATABASE_URL": "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test",
        "PARSER_SEMANTIC_MODE": "lexical",
        "PARSER_ENV_FILE": str(tmp_path / "missing.env"),
    })
    completed = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        capture_output=True,
        text=True,
        timeout=300,
        env=env,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "native imports ok" in completed.stdout
