"""Детерминированная свёртка старых tool-результатов при сборке model-запроса.

История ReAct-прогона пересылается модели целиком — на тяжёлых наблюдениях это
×2–3 лишнего input (замеры: пик 87K из окна 138K у парсера, 36.6K у
нормализатора). Ответы инструментов типизированы, поэтому «что выбросить»
решает код, не LLM: последние `keep_rounds` раундов (AIMessage c tool_calls +
его ToolMessage-ответы) уходят целиком, более старые tool-результаты
сворачиваются в детерминированный дайджест.

Ключевое: свёртка применяется к **запросу** (`wrap_model_call` + `override`),
персистентная история (state, checkpoint-ledger, трасса) остаётся полной —
сжатие не уничтожает вечную память и обратимо в любой момент. Опционально
`fold_calls=True` так же сворачивает большие args старых AI tool calls.
"""

from collections.abc import Callable
import json
from typing import Any

from langchain.agents.middleware import wrap_model_call
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

COMPACTED_PREFIX = "[compacted]"


def _as_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False, default=str)


def digest_tool_message(message: ToolMessage, preview: int) -> str:
    text = _as_text(message.content)
    head = text[:preview]
    return (
        f"{COMPACTED_PREFIX} {message.name or 'unknown'} status={message.status} "
        f"bytes={len(text)}|{head}"
    )


def fold_tool_messages(
    messages: list[BaseMessage], keep_rounds: int, preview: int = 120,
) -> tuple[list[BaseMessage], int]:
    """Возвращает (сообщения, число свёрток); исходный список не мутируется.

    Раунд = AIMessage с tool_calls и следующие за ним ToolMessage. Последние
    `keep_rounds` раундов не трогаем; ToolMessage старше — сворачиваем в
    дайджест (tool_call_id/status сохранены — пару AIMessage↔ToolMessage это
    не ломает). Уже свёрнутые не сворачиваем повторно (идемпотентно).
    """
    if keep_rounds < 0:
        raise ValueError("keep_rounds must be >= 0")
    round_starts = [
        index for index, message in enumerate(messages)
        if isinstance(message, AIMessage) and message.tool_calls
    ]
    if len(round_starts) <= keep_rounds:
        return messages, 0
    boundary = len(messages) if keep_rounds == 0 else round_starts[len(round_starts) - keep_rounds]

    folded: list[BaseMessage] = []
    folds = 0
    for index, message in enumerate(messages):
        if (
            index < boundary
            and isinstance(message, ToolMessage)
            and not _as_text(message.content).startswith(COMPACTED_PREFIX)
        ):
            folded.append(message.model_copy(update={"content": digest_tool_message(message, preview)}))
            folds += 1
        else:
            folded.append(message)
    return folded, folds


def fold_tool_call_arguments(
    messages: list[BaseMessage], keep_rounds: int, preview: int = 120,
) -> tuple[list[BaseMessage], int]:
    """Сворачивает args старых AI tool calls, сохраняя id/name и JSON-форму.

    Выполненные вызовы не переисполняются: модели нужны операция и итог, а не
    повтор многокилобайтного draft в каждом запросе. Полная история не мутируется.
    """
    round_starts = [
        index for index, message in enumerate(messages)
        if isinstance(message, AIMessage) and message.tool_calls
    ]
    if len(round_starts) <= keep_rounds:
        return messages, 0
    boundary = len(messages) if keep_rounds == 0 else round_starts[len(round_starts) - keep_rounds]
    folded: list[BaseMessage] = []
    folds = 0
    for index, message in enumerate(messages):
        if index >= boundary or not isinstance(message, AIMessage) or not message.tool_calls:
            folded.append(message)
            continue
        calls = []
        changed = False
        for call in message.tool_calls:
            args = call.get("args", {})
            serialized = json.dumps(args, ensure_ascii=False, default=str)
            if args.get("_compacted") is True or len(serialized) <= preview:
                calls.append(dict(call))
                continue
            calls.append({**call, "args": {
                "_compacted": True,
                "argument_bytes": len(serialized),
                "preview": serialized[:preview],
            }})
            changed = True
            folds += 1
        folded.append(message.model_copy(update={"tool_calls": calls}) if changed else message)
    return folded, folds


def compaction_middleware(
    keep_rounds: int,
    preview: int = 120,
    on_fold: Callable[[int], None] | None = None,
    fold_calls: bool = False,
):
    """Middleware для `create_agent(middleware=[...])`: fold на каждом model-call.

    `on_fold(count)` — хук наблюдения (трасса/метрики агента), вызывается только
    когда свёртка реально произошла. `fold_calls` дополнительно сворачивает
    аргументы старых AI tool calls; count тогда включает оба вида элементов.
    """

    @wrap_model_call
    def compact_before_model(request, handler):
        messages, folds = fold_tool_messages(request.messages, keep_rounds, preview)
        if fold_calls:
            messages, call_folds = fold_tool_call_arguments(messages, keep_rounds, preview)
            folds += call_folds
        if folds == 0:
            return handler(request)
        if on_fold is not None:
            on_fold(folds)
        return handler(request.override(messages=messages))

    return compact_before_model
