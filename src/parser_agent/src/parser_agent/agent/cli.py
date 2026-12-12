import argparse

from langchain.agents import create_agent

from .checkpoint import trajectory_checkpoint
from .middleware import handle_tool_errors
from .model import make_model
from .observation import run_observation
from .prompts import prompt_hash, system_prompt as assemble_system_prompt
from .tools import REGISTRY_TOOLS


def make_agent():
    prompt = assemble_system_prompt()
    agent = create_agent(
        make_model(),
        tools=REGISTRY_TOOLS,
        middleware=[handle_tool_errors, trajectory_checkpoint],
        system_prompt=prompt,
    )
    # Хэш системного промпта в trajectory: трасса становится воспроизводимой
    # и по схеме, уходящей модели (она меняется с каждой правкой домена).
    try:
        agent.system_prompt_sha256 = prompt_hash(prompt)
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
