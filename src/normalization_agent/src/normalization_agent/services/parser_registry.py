"""Библиотечное чтение реестра parser-agent (соседний пакет).

Единая точка, где нормализатор заглядывает в active release парсеров: держим
один greppable-шов вместо разбросанных lazy-импортов чужих репозиториев.
TODO(shared-kernel): вынести в общий слой вместе с эмбеддинг-механизмами.
"""
from parser_agent.domain import RegistrySnapshot


def load_active() -> RegistrySnapshot:
    from parser_agent.services import runtime as parser_runtime

    return parser_runtime.load_active()
