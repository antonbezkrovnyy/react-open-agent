"""Exercise hybrid reference retrieval through one agent-facing tool."""

import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "parser_agent" / "src"))
os.environ["MP_SIEM_DOCS_DIR"] = str(ROOT.parent.parent / "docs" / "mp_siem_28.0")

from dotenv import load_dotenv
from parser_agent.agent import tools

load_dotenv(ROOT.parent / "parser_agent" / ".env")
result = tools.search_mp_siem_reference.func("naive timestamp timezone", limit=5, snippet_chars=700)
assert result["ok"], result
assert result["provider_mode"] == "hybrid", result
assert result["items"], result
assert any(item.get("semantic_score") is not None for item in result["items"]), result
print({
    "provider_mode": result["provider_mode"],
    "match_mode": result["match_mode"],
    "titles": [(item["title"], item.get("semantic_score")) for item in result["items"]],
    "truncated": [item["snippet_truncated"] for item in result["items"]],
})
