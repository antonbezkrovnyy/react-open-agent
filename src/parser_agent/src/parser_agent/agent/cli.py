import argparse
import json

from agent_core.compaction import compaction_middleware
from langchain.agents import create_agent
from langgraph.config import get_stream_writer

from parser_agent.engine import execute_observation
from parser_agent.services import runtime
from .checkpoint import trajectory_checkpoint
from .limits import compaction_settings
from .middleware import handle_tool_errors
from .model import make_model
from .modes import TargetMode
from .observation import run_observation
from .prompts import prompt_hash, system_prompt as assemble_system_prompt
from .tools import registry_tools


def _emit_fold(folds: int) -> None:
    """on_fold живёт вне loop (агент один на CLI), поэтому факт свёртки едет
    тем же custom-каналом, что checkpoint; вне stream-контекста — no-op."""
    try:
        get_stream_writer()({"kind": "compaction", "folded": folds})
    except Exception:
        pass


def make_agent(target_mode: TargetMode = "native"):
    prompt = assemble_system_prompt(target_mode)
    compaction = compaction_settings()
    agent = create_agent(
        make_model(),
        tools=registry_tools(target_mode),
        middleware=[
            handle_tool_errors,
            trajectory_checkpoint,
            compaction_middleware(
                compaction["keep_rounds"], compaction["preview_chars"], on_fold=_emit_fold, fold_calls=True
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


def run_raw(agent, raw: str, target_mode: TargetMode = "native"):
    """Покрытая RAW не создаёт case и не вызывает LLM; остальные идут в research."""
    direct = execute_observation(runtime.load_active(), raw)
    if direct["ok"]:
        result = {
            "status": direct["status"],
            "dispatch_status": direct["dispatch_status"],
            "parser_id": direct["parser_id"],
            "captures": direct["captures"],
            "residual": direct["residual"],
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return result
    result = run_observation(agent, raw, target_mode=target_mode)
    from parser_agent.entrypoints import trace_analysis

    analysis = trace_analysis.maybe_run(trigger="cli")
    if analysis["due"]:
        print(json.dumps({
            "trace_analysis_id": analysis["run"]["analysis_id"],
            "trace_analysis_status": analysis["run"]["status"],
        }, ensure_ascii=False))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Registry-native parser agent 1.0.0")
    parser.add_argument("raw", nargs="?", help="RAW-строка; без аргумента запускается диалог.")
    parser.add_argument("--target-mode", choices=["native", "mp", "coordinated"], default="native")
    args = parser.parse_args()
    agent = make_agent(args.target_mode)
    if args.raw is not None:
        run_raw(agent, args.raw, args.target_mode)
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
            run_raw(agent, raw, args.target_mode)
