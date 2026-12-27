"""Run inside an MP client image and emit one JSON official remote compile/replay report."""

import json

from remote_cisco_case import FORMULA_PATH, evidence_cases

from mp_siem_sdk import MpRemoteConfig, config_from_env, get_mp_siem_sdk

config = config_from_env()
assert isinstance(config, MpRemoteConfig) and config.profile == "mp_siem_28.0", config
report = get_mp_siem_sdk().validate(FORMULA_PATH.read_text(encoding="utf-8"), evidence_cases(), config)
print(json.dumps({"profile": config.profile, "validation": report.model_dump(mode="json")}, ensure_ascii=False))
assert report.ok and report.graph_ok and report.replay_ok, report.model_dump(mode="json")
