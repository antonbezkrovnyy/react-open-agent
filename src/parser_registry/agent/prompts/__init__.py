import hashlib
from importlib.resources import files


PROMPT_VERSION = "registry-v1"


def load_prompt(filename: str) -> str:
    return files(__package__).joinpath(filename).read_text(encoding="utf-8")


def prompt_hash(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


REGISTRY_RESEARCH_PROMPT = load_prompt("registry_research.md")
REGISTRY_SYSTEM_PROMPT = load_prompt("registry_system.md")


__all__ = [
    "PROMPT_VERSION",
    "REGISTRY_RESEARCH_PROMPT",
    "REGISTRY_SYSTEM_PROMPT",
    "load_prompt",
    "prompt_hash",
]
