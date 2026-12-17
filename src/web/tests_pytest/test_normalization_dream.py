from types import SimpleNamespace

from normalization_agent.entrypoints import dream_runner
from web.server.normalization_service import NormalizationRegistryService


def test_web_apply_uses_durable_scheduler_and_keeps_report_shape(monkeypatch):
    service = NormalizationRegistryService()
    service._snapshot = SimpleNamespace(version=1)
    calls = []

    def scheduled(**kwargs):
        calls.append(kwargs)
        return {
            "ok": True,
            "runs": [{
                "mode": "apply",
                "status": "succeeded",
                "dream_run_id": "run-1",
                "report": {"application": {"ok": True, "publication": {"version": 1}}},
            }],
        }

    monkeypatch.setattr(dream_runner, "maybe_run", scheduled)
    result = service.dream_apply()
    assert calls == [{"trigger": "webui", "apply": True, "force": True}]
    assert result["ok"] is True
    assert result["application"]["ok"] is True
    assert result["dream_run_id"] == "run-1"
    assert result["status"] == "succeeded"
