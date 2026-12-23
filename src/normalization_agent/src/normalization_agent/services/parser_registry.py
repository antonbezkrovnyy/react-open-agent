"""Библиотечное чтение реестра parser-agent (соседний пакет).

Единая точка, где нормализатор заглядывает в active release парсеров: держим
один greppable-шов вместо разбросанных lazy-импортов чужих репозиториев.
Шов осознанный (не долг): `parser_agent.services.runtime` — публичный фасад
парсера, а не его внутренность; общего ядра для чужого реестра не бывает.
"""
from parser_agent.domain import RegistrySnapshot


def load_active() -> RegistrySnapshot:
    from parser_agent.services.runtime import runtime as parser_runtime

    return parser_runtime.load_active()
