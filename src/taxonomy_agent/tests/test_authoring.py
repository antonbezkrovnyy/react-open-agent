from taxonomy_agent.services import authoring


def test_mp_authoring_binds_runtime_and_preserves_default_budget(monkeypatch):
    captured = {}

    def run(runtime, parser_id, raw, task, **kwargs):
        captured.update({
            "runtime": runtime,
            "parser_id": parser_id,
            "raw": raw,
            "task": task,
            **kwargs,
        })
        return {"ok": True}

    monkeypatch.setattr(authoring, "run_suggest", run)
    runtime = object()
    agent_factory = object()
    model_factory = object()
    result = authoring.AuthoringMpTaxonomy(runtime).research(
        "custom.event",
        "raw",
        agent_factory=agent_factory,
        model_factory=model_factory,
    )

    assert result == {"ok": True}
    assert captured["runtime"] is runtime
    assert captured["parser_id"] == "custom.event"
    assert captured["raw"] == "raw"
    assert captured["recursion_limit"] == authoring.TAXONOMY_AGENT_RECURSION_LIMIT
    assert captured["agent_factory"] is agent_factory
    assert captured["model_factory"] is model_factory
    assert captured["target_mode"] == "native"
