from rule_orchestration import render_mp_formula, replay_synthetic_rubackup_603
from rule_orchestration.domain.models.bundle import MpSiemVariant, NativeVariant


def test_combined_offline_run_validates_native_and_mp_independently() -> None:
    bundle = replay_synthetic_rubackup_603()

    native = bundle.target("native")
    mp = bundle.target("mp_siem_28.0")
    assert isinstance(native, NativeVariant)
    assert isinstance(mp, MpSiemVariant)
    assert native.states.validation.state == "passed"
    assert native.states.replay.state == "passed"
    assert native.states.external.state == "not_applicable"
    assert mp.states.validation.state == "passed"
    assert mp.states.replay.state == "pending"
    assert mp.states.external.state == "unavailable"
    assert render_mp_formula(bundle).startswith("TEXT = '")
