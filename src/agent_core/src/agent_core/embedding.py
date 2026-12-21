"""Механизм эмбеддингов (переехало из parser_agent.services.semantic без изменений).

Ядро не читает конфигурацию и не строит клиент: имя модели и OpenAI-клиент
приходят параметрами — конфиг и сетевой клиент живут у агентов (services).
Лексический скоринг — чистый механизм фолбэка, тот же у обоих агентов.
"""

import math
import re


def normalize_vector(vector: list[float]) -> list[float]:
    """Return a finite unit vector or reject malformed provider data before indexing."""
    try:
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in vector):
            raise ValueError("embedding_provider_invalid_vector")
        values = [float(value) for value in vector]
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("embedding_provider_invalid_vector") from error
    if not values or any(not math.isfinite(value) for value in values):
        raise ValueError("embedding_provider_invalid_vector")
    norm = math.hypot(*values)
    if not math.isfinite(norm):
        raise ValueError("embedding_provider_invalid_vector")
    if norm == 0:
        raise ValueError("embedding_provider_returned_zero_vector")
    return [value / norm for value in values]


def encode(client, text: str, model: str) -> list[float]:
    response = client.embeddings.create(model=model, input=text)
    return normalize_vector(list(response.data[0].embedding))


def encode_many(client, texts: list[str], model: str) -> list[list[float]]:
    if not texts:
        return []
    response = client.embeddings.create(model=model, input=texts)
    return [normalize_vector(list(item.embedding)) for item in response.data]


def lexical_score(query: str, text: str, name: str) -> float:
    tokens = set(re.findall(r"[A-Za-z0-9_]+", query.lower()))
    if not tokens:
        return 0.0
    text_tokens = set(re.findall(r"[A-Za-z0-9_]+", text.lower()))
    overlap = len(tokens.intersection(text_tokens)) / len(tokens)
    name_hits = sum(token in name.lower() for token in tokens) / len(tokens)
    return round(min(1.0, overlap + 0.15 * name_hits), 6)
