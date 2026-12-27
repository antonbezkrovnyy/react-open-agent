"""Typed settings loading shared by all agents.

Ядро по-прежнему не читает конфигурацию: агент объявляет typed ``Settings``
(наследник :class:`AgentSettingsBase`) и передаёт сюда имя env-переменной,
выбирающей env-файл, и опциональные валидации. Единый приоритет значений во
всей экосистеме: явный аргумент вызова (init kwargs / CLI) → process env →
выбранный env-файл → code default.
"""

from __future__ import annotations

from dotenv import dotenv_values
from functools import lru_cache
import os
from pathlib import Path
from typing import Protocol, TypeVar

from pydantic_settings import BaseSettings, SettingsConfigDict


class AgentSettingsBase(BaseSettings):
    """База агентских Settings: frozen, неизвестные ключи игнорируются.

    ``env_file`` намеренно ``None``: файл выбирает загрузчик, поэтому приоритет
    у всех агентов одинаковый (process env важнее env-файла). Значения файла
    по-прежнему важнее code default.
    """

    model_config = SettingsConfigDict(env_file=None, extra="ignore", populate_by_name=True, frozen=True)


class DatabaseUrlSettings(Protocol):
    """Structural contract for Settings that own a PostgreSQL DSN field."""

    database_url: str


SettingsT = TypeVar("SettingsT", bound=AgentSettingsBase)


def settings_aliases(cls: type[BaseSettings]) -> dict[str, str]:
    """``validation_alias -> field name``; публичный env-контракт для catalog-тестов."""

    return {
        str(field.validation_alias): name
        for name, field in cls.model_fields.items()
        if isinstance(field.validation_alias, str)
    }


def resolve_env_file(explicit: str | None, env_var: str, default: str = ".env") -> str:
    """Выбор env-файла: явный аргумент → env-переменная → default; абсолютный путь."""

    raw = explicit if explicit is not None else (os.getenv(env_var) or default)
    return str(Path(raw).resolve())


def file_state(path: str) -> int:
    """``st_mtime_ns`` выбранного env-файла; 0 без файла — часть fingerprint кэша."""

    try:
        return Path(path).stat().st_mtime_ns
    except OSError:
        return 0


def env_fingerprint() -> tuple[tuple[str, str], ...]:
    """Полный снимок process env; любое изменение env требует нового Settings."""

    return tuple(sorted(os.environ.items()))


@lru_cache(maxsize=64)
def _load_cached(
    settings_cls: type[SettingsT],
    path: str,
    modified_ns: int,
    environment: tuple[tuple[str, str], ...],
) -> SettingsT:
    """Один инстанс на точное состояние env/файла; invalidation сохраняет test isolation."""

    del environment, modified_ns  # только часть ключа кэша; BaseSettings читает os.environ сам.
    return settings_cls(_env_file=path)  # pyright: ignore[reportCallIssue] — pydantic-settings plugin не видит _env_file


def load_settings(
    settings_cls: type[SettingsT],
    *,
    env_file_var: str,
    default_env_file: str = ".env",
    explicit_env_file: str | None = None,
) -> SettingsT:
    """Загрузить typed Settings с единым приоритетом init > env > env-файл > default."""

    path = resolve_env_file(explicit_env_file, env_file_var, default_env_file)
    return _load_cached(settings_cls, path, file_state(path), env_fingerprint())


def require_postgres_url(settings: DatabaseUrlSettings, env_name: str, *, required: bool = True) -> None:
    """Общая валидация DSN: обязателен при runtime и только postgresql+psycopg."""

    url = settings.database_url
    if required and not url:
        raise RuntimeError(f"{env_name} is required")
    if url and not url.startswith("postgresql+psycopg://"):
        raise ValueError(f"{env_name} must use postgresql+psycopg")


def public_settings_dict(
    settings: BaseSettings,
    *,
    secret_fields: frozenset[str],
    url_fields: frozenset[str],
) -> dict[str, object]:
    """Диагностика без credentials: секреты → bool, URL/DSN → ``<redacted>``."""

    result: dict[str, object] = {}
    for name in type(settings).model_fields:
        value = getattr(settings, name)
        if name in secret_fields:
            result[name] = bool(value)
        elif name in url_fields:
            result[name] = "<redacted>" if value else None
        else:
            result[name] = value
    return result


def dotenv_values_cached(path: str, modified_ns: int) -> dict[str, str | None]:
    """Values выбранного env-файла для non-alias имен (например, MP SDK adapter)."""

    del modified_ns  # часть ключа кэша
    return dotenv_values(path)
