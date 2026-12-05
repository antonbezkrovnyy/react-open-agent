import hashlib
import json
import re

from pydantic import BaseModel, ConfigDict


NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*$")
PARSER_ID = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+$")


def canonical_hash(payload: object) -> str:
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class RegistryModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
