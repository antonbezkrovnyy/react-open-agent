"""Generate and verify the deterministic RuBackup Native/MP offline artifacts."""

import json
from pathlib import Path

from rule_orchestration import RuleController, render_mp_formula, replay_synthetic_rubackup_603


def main() -> None:
    bundle = replay_synthetic_rubackup_603()
    formula = render_mp_formula(bundle)
    native = bundle.target("native")
    mp = bundle.target("mp_siem_28.0")
    assert native.states.validation.state == "passed"
    assert native.states.replay.state == "passed"
    assert mp.states.validation.state == "passed"
    assert mp.states.replay.state == "pending"
    assert mp.states.external.state == "unavailable"

    output = Path(__file__).parent / "rubackup_603"
    output.mkdir(parents=True, exist_ok=True)
    (output / "formula.xp").write_text(formula, encoding="utf-8")
    (output / "bundle.json").write_text(RuleController.dumps(bundle) + "\n", encoding="utf-8")
    summary = {
        "rule_id": bundle.rule_id,
        "spec_hash": bundle.spec.content_hash,
        "evidence_hash": bundle.spec.evidence_hash,
        "taxonomy_reference_hash": mp.taxonomy_reference_hash,
        "native": {
            "validation": native.states.validation.state,
            "replay": native.states.replay.state,
            "external": native.states.external.state,
        },
        "mp_siem_28.0": {
            "validation": mp.states.validation.state,
            "replay": mp.states.replay.state,
            "external": mp.states.external.state,
        },
        "formula": "formula.xp",
        "bundle": "bundle.json",
        "evidence": "synthetic_non_vendor_confirmed",
    }
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
