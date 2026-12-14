"""Общие примитивы сборки промптов (переехали из agent/prompts обоих агентов без изменений).

Идентичность промпта прогона — хэш собранного текста; граница <log> —
единственная защита от инъекции из наблюдаемых данных.
"""

import hashlib
import re

LOG_MARKER = re.compile(r"</?log>")


def prompt_hash(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def escape_log_markers(raw: str) -> str:
    # Маркеры внутри RAW экранируются обратным слэшем: модель видит данные
    # дословно, но подделать закрытие блока не может.
    return LOG_MARKER.sub(lambda match: match.group(0)[0] + "\\" + match.group(0)[1:], raw)


def unwrap_json_fence(content: str) -> str:
    # Ответ модели может прийти в markdown-обёртке несмотря на запрет —
    # снимаем её честно, последний блок предпочтительнее (переехало из loop парсера).
    stripped = content.strip()
    blocks = list(re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, flags=re.DOTALL | re.IGNORECASE))
    if blocks:
        return blocks[-1].group(1).strip()
    lines = stripped.splitlines()
    if len(lines) >= 2 and lines[0].strip().lower() in {"```", "```json"} and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return stripped
