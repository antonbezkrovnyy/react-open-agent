"""web_search нормализатора: гарды обезличивания парсерного SearXNG-сервиса, сеть не трогается."""
from types import SimpleNamespace

from normalization_agent.domain.models.registry import NormalizationSnapshot


def test_web_search_guards_reject_raw_and_delegate_success(monkeypatch):
    """Гарды обезличивания — те же, что у парсера (общий сервис), сеть не трогается."""
    from normalization_agent.agent import tools as tools_module
    from normalization_agent.agent.tools import TOOL_ERROR_CODES, build_tools

    assert {"empty_query", "unsafe_query", "invalid_limit", "searxng_unavailable"} <= TOOL_ERROR_CODES
    session = SimpleNamespace(
        parser_id="test.auth", message="", raw="", candidate=lambda: NormalizationSnapshot(),
        allow_save=False, saved_drafts=set(),
    )
    web_search = {item.name: item for item in build_tools(session)}["web_search"]
    assert web_search.mutates is False
    assert web_search.invoke({"query": ""})["error"] == "empty_query"
    # гарды: IP и мультистрока/длина >300 (как в parser test_web_search) — до любой сети
    assert web_search.invoke({"query": "solaris sshd 192.0.2.1 denied"})["error"] == "unsafe_query"
    assert web_search.invoke({"query": "Junos denied\n<134>Oct 21 host sshd[1]: Accepted"})["error"] == "unsafe_query"
    assert web_search.invoke({"query": "solaris sshd auth.info message id", "limit": 11})["error"] == "invalid_limit"
    monkeypatch.setattr(
        tools_module, "searxng_search",
        lambda query, limit: {"ok": True, "query": query, "count": 0, "results": []},
    )
    assert web_search.invoke({"query": "solaris sshd auth.info", "limit": 3})["ok"] is True
