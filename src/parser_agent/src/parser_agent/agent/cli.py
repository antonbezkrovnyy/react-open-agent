import argparse
import json

from agent_core.compaction import compaction_middleware
from langchain.agents import create_agent
from langgraph.config import get_stream_writer

from parser_agent.config import Settings
from parser_agent.engine import execute_observation
from parser_agent.services.runtime import runtime
from .checkpoint import trajectory_checkpoint
from .limits import compaction_settings
from .middleware import handle_tool_errors
from .model import make_model
from .modes import StandaloneTargetMode, TargetMode, add_target_mode_argument, standalone_target_mode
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


def _make_agent(target_mode: TargetMode):
    Settings.bind_external_adapters()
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


def make_agent(target_mode: StandaloneTargetMode | None = None):
    """Build a standalone agent; there is deliberately no implicit native default."""
    return _make_agent(standalone_target_mode(target_mode))


def run_raw(agent, raw: str, target_mode: StandaloneTargetMode | None = None):
    """Execute the selected runtime without LLM when covered; otherwise research it."""
    selected_mode = standalone_target_mode(target_mode)
    if selected_mode == "mp":
        from parser_agent.services.mp import runtime as mp_runtime

        direct = mp_runtime.execute_observation(raw)
        if direct["ok"]:
            print(json.dumps(direct, ensure_ascii=False, indent=2))
            return direct
        if direct["status"] != "unknown":
            raise RuntimeError(direct["status"])
        return run_observation(agent, raw, target_mode=selected_mode)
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
    result = run_observation(agent, raw, target_mode=selected_mode)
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
    add_target_mode_argument(parser)
    args = parser.parse_args()
    selected_mode = standalone_target_mode(args.target_mode)
    agent = make_agent(selected_mode)
    if args.raw is not None:
        run_raw(agent, args.raw, selected_mode)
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
            run_raw(agent, raw, selected_mode)

