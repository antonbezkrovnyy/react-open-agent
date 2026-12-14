import argparse

from agent_core.compaction import compaction_middleware
from langchain.agents import create_agent
from langgraph.config import get_stream_writer

from .checkpoint import trajectory_checkpoint
from .limits import compaction_settings
from .middleware import handle_tool_errors
from .model import make_model
from .observation import run_observation
from .prompts import prompt_hash, system_prompt as assemble_system_prompt
from .tools import REGISTRY_TOOLS


def _emit_fold(folds: int) -> None:
    """on_fold живёт вне loop (агент один на CLI), поэтому факт свёртки едет
    тем же custom-каналом, что checkpoint; вне stream-контекста — no-op."""
    try:
        get_stream_writer()({"kind": "compaction", "folded": folds})
    except Exception:
        pass


def make_agent():
    prompt = assemble_system_prompt()
    compaction = compaction_settings()
    agent = create_agent(
        make_model(),
        tools=REGISTRY_TOOLS,
        middleware=[
            handle_tool_errors,
            trajectory_checkpoint,
            compaction_middleware(
                compaction["keep_rounds"], compaction["preview_chars"], on_fold=_emit_fold
            ),
        ],
        system_prompt=prompt,
    )
    # Хэш системного промпта в trajectory: трасса становится воспроизводимой
    # и по схеме, уходящей модели (она меняется с каждой правкой домена).
    try:
        setattr(agent, "system_prompt_sha256", prompt_hash(prompt))
    except Exception:
        pass
    return agent


def main() -> None:
    parser = argparse.ArgumentParser(description="Registry-native parser agent 1.0.0")
    parser.add_argument("raw", nargs="?", help="RAW-строка; без аргумента запускается диалог.")
    args = parser.parse_args()
    agent = make_agent()
    if args.raw is not None:
        run_observation(agent, args.raw)
        return
    print("\nRegistry parser 1.0.0. Каждая строка — независимое наблюдение. /exit — выход.")
    while True:
        try:
            raw = input("\nRAW: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if raw == "/exit":
            break
        if raw:
            run_observation(agent, raw)
