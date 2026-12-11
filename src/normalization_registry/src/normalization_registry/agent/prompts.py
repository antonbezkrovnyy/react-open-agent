from pathlib import Path


PROMPT_VERSION = "normalization-v2"


def load_prompt(name: str = "registry_research") -> str:
    return Path(__file__).with_name("prompts").joinpath(f"{name}.md").read_text(encoding="utf-8").strip()


NORMALIZATION_PROMPT = load_prompt()
