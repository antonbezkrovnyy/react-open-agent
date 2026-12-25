import types
from dataclasses import dataclass

from pydantic import BaseModel, Field

from agent_core.checks import main_domain_docs, main_error_codes


@dataclass
class FakeSpec:
    code: str
    llm: bool
    recovery: str
    dynamic: bool = False


def _catalog(**specs: FakeSpec) -> dict[str, FakeSpec]:
    return {spec.code: spec for spec in specs.values()}


def test_error_codes_blocks_llm_code_without_recovery(tmp_path):
    catalog = _catalog(
        a=FakeSpec("llm_needs_recovery", True, ""),
        b=FakeSpec("internal_code", False, ""),
    )
    assert main_error_codes(catalog, tmp_path) == 1


def test_error_codes_warns_but_passes_when_coverage_missing(tmp_path):
    catalog = _catalog(a=FakeSpec("some_code", True, "почини"))
    # код не найден в тестах — warning, не блокировка
    assert main_error_codes(catalog, tmp_path) == 0


def test_error_codes_passes_when_code_pinned_in_tests(tmp_path):
    (tmp_path / "test_pin.py").write_text('assert code == "some_code"\n', encoding="utf-8")
    catalog = _catalog(a=FakeSpec("some_code", True, "почини"))
    assert main_error_codes(catalog, tmp_path) == 0


def test_error_codes_accepts_full_dynamic_literal_as_behavioral_coverage(tmp_path, capsys):
    (tmp_path / "test_pin.py").write_text(
        'assert errors == ["invalid_ip:src.ip:not-an-ip"]\n',
        encoding="utf-8",
    )
    catalog = _catalog(a=FakeSpec("invalid_ip", True, "исправь IP", dynamic=True))

    assert main_error_codes(catalog, tmp_path, verbose=True) == 0
    output = capsys.readouterr().out
    assert "✅" in output
    assert "Отсутствуют в тестах" not in output


class Documented(BaseModel):
    """Полностью описанная модель."""

    field: str = Field(description="описание")


class Undocumented(BaseModel):
    field: str = Field()


def _module(name: str, *models) -> types.ModuleType:
    module = types.ModuleType(name)
    for model in models:
        setattr(module, model.__name__, model)
    return module


def test_domain_docs_flags_missing_docstring_and_description():
    module = _module("fake_domain", Documented, Undocumented)
    assert main_domain_docs([module], set()) == 1


def test_domain_docs_respects_allow_missing():
    class WithDiscriminator(BaseModel):
        """Модель со служебным дискриминатором без description."""

        kind: str = Field()
        field: str = Field(description="описание")

    module = _module("fake_domain", WithDiscriminator)
    assert main_domain_docs([module], {"WithDiscriminator.kind"}) == 0
