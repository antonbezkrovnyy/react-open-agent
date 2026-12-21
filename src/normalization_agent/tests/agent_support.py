"""Общие помощники агентских тестов (цикл, лимиты, compaction).

Вынесено из `test_normalization_agent.py`, чтобы контур ответственности цикла
проверялся из нескольких файлов, как у парсера (`test_agent_loop.py` /
`test_agent_limits.py` / `test_checkpoint.py`), без копирования помощников.
"""
from langchain_core.messages import AIMessage

from normalization_agent import agent as normalization_agent
from normalization_agent.domain.models.response import NormalizationResponse


def fake_model(monkeypatch):
    monkeypatch.setattr(normalization_agent, "make_model", lambda: object())


def accepted(tools, parser_id, reason, usage=None, decision="extend"):
    validation = tools["validate_draft"].invoke({})
    assert validation["ok"] is True, validation
    response = NormalizationResponse(
        decision=decision,
        parser_id=parser_id,
        reason=reason,
        state_hash=validation["state_hash"],
    )
    return AIMessage(content=response.model_dump_json(), **({} if usage is None else {"usage_metadata": usage}))


def blocked(parser_id, reason):
    response = NormalizationResponse(
        decision="blocked",
        parser_id=parser_id,
        reason=reason,
        limitations=[reason],
    )
    return AIMessage(content=response.model_dump_json())
