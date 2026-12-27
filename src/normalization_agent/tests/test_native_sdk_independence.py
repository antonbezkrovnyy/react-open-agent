"""Native composition roots must not load mp_siem_sdk — verified with blocked import.

AST-сканер границ не видит транзитивные цепочки; этот тест в свежем интерпретаторе
ставит meta_path-блокировку на ``mp_siem_sdk`` и импортирует все native-входы.
Любая module-level цепочка к SDK упадёт с ImportError и тест провалится.
"""

import os
import subprocess
import sys

NATIVE_MODULES = (
    "normalization_agent.entrypoints.api",
    "normalization_agent.entrypoints.cli",
    "normalization_agent.entrypoints.ingest",
    "normalization_agent.entrypoints.dream_runner",
    "normalization_agent.agent.loop",
    "normalization_agent.services.runtime",
    "normalization_agent.services.native.runtime",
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
        "NORMALIZATION_MODE": "native",
        "PARSER_DATABASE_URL": "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test",
        "NORMALIZATION_DATABASE_URL": "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test",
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
