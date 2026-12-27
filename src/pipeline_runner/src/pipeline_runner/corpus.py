"""Corpus loading and conservative structural family grouping.

Единица параллелизма — семейство формата: строки одного файла группируются
детерминированной структурной подписью (host/tag + форма payload). Подпись
намеренно консервативна и vendor-neutral: неизвестное — отдельное семейство.
Смысловую группировку форматов делает parser-агент; runner только планирует.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

PRI_RE = re.compile(r"^<(\d{1,3})>")
ENVELOPE_RE = re.compile(
    r"^(?:(?P<ts>\w{3}\s+\w{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}|\w{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}"
    r"|\w{3}\s+\d{1,2}\s+\d{4}|\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)\s+)?"
    r"(?P<rest>.*)$",
)
KV_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_.\-]*)=")
NON_WORD_RE = re.compile(r"[^A-Za-z0-9_.\-]+")


@dataclass(frozen=True)
class CorpusLine:
    """One RAW line with its 1-based number and structural family id."""

    number: int
    raw: str
    family_id: str


@dataclass(frozen=True)
class Corpus:
    """A loaded corpus file split into structural families and scheduling batches."""

    path: Path
    lines: tuple[CorpusLine, ...]
    families: tuple[str, ...]

    def family_lines(self, family_id: str) -> tuple[CorpusLine, ...]:
        return tuple(line for line in self.lines if line.family_id == family_id)

    def batches(self, family_id: str, batch_size: int) -> tuple[tuple[CorpusLine, ...], ...]:
        lines = self.family_lines(family_id)
        return tuple(lines[index : index + batch_size] for index in range(0, len(lines), batch_size))


def _payload_shape(payload: str) -> str:
    keys = KV_RE.findall(payload)
    if keys:
        unique = sorted(dict.fromkeys(keys))[:24]
        return "kv:" + ",".join(unique)
    if payload.count(",") >= 5:
        return f"csv:{len(payload.split(','))}"
    head = NON_WORD_RE.sub("_", payload[:24]).strip("_")
    return f"text:{head or 'empty'}"


def line_signature(raw: str) -> str:
    """Deterministic structural signature; unknown lines degrade to their own family."""

    stripped = raw.strip()
    if not stripped:
        return "empty"
    without_pri = PRI_RE.sub("", stripped, count=1)
    match = ENVELOPE_RE.match(without_pri)
    rest = (match.group("rest") if match else without_pri).strip()
    tokens = rest.split(None, 2)
    if tokens and tokens[0].endswith(":") and len(tokens) >= 2 and "=" not in tokens[0]:
        host = ""
        tag = tokens[0].rstrip(":")
        payload = tokens[1] + (" " + tokens[2] if len(tokens) > 2 else "")
    elif len(tokens) >= 3 and "=" not in tokens[0] and tokens[1].endswith(":"):
        host = tokens[0]
        tag = tokens[1].rstrip(":")
        payload = tokens[2]
    elif tokens:
        host = ""
        tag = tokens[0][:32]
        payload = rest[len(tokens[0]) :].strip()
    else:
        host, tag, payload = "", "", rest
    shape = _payload_shape(payload)
    digest = hashlib.sha1(f"{host}|{tag}|{shape}".encode("utf-8")).hexdigest()[:12]
    return digest


def load_corpus(path: Path) -> Corpus:
    """Read a corpus file and group lines into structural families (deterministic)."""

    text = path.read_text(encoding="utf-8")
    lines: list[CorpusLine] = []
    families: dict[str, None] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        family_id = line_signature(raw)
        lines.append(CorpusLine(number=number, raw=raw, family_id=family_id))
        families.setdefault(family_id, None)
    return Corpus(path=path, lines=tuple(lines), families=tuple(families))
