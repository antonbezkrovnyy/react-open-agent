import json
from pathlib import Path

from mp_siem_sdk import MpReferenceSearch


def test_reference_search_is_bounded_and_uses_all_documents(tmp_path: Path) -> None:
    documents = []
    for document_id, title, content in [
        ("1", "csv", "Function csv splits strings"),
        ("2", "datetime", "Datetime preserves numeric offset"),
    ]:
        page = tmp_path / "pages" / f"{document_id}.md"
        page.parent.mkdir(exist_ok=True)
        page.write_text(content, encoding="utf-8")
        documents.append({
            "id": document_id,
            "reuseid": None,
            "title": title,
            "section_path": ["Reference", title],
            "url": f"https://example/{document_id}",
            "api_url": f"https://example/api/{document_id}",
            "raw": f"raw/{document_id}.json",
            "markdown": f"pages/{document_id}.md",
            "content_sha256": "x" * 64,
            "content_bytes": len(content),
            "ok": True,
            "error": None,
        })
    (tmp_path / "manifest.json").write_text(json.dumps({"documents": documents}), encoding="utf-8")
    found = MpReferenceSearch(tmp_path).search("offset", snippet_chars=100)
    assert found["ok"] and found["total"] == 1
    assert found["items"][0]["title"] == "datetime"
    assert found["provider_mode"] == "lexical"
    assert found["match_mode"] == "and"
    assert MpReferenceSearch(tmp_path).search("missing")["items"] == []
    fallback = MpReferenceSearch(tmp_path).search("missing datetime")
    assert fallback["match_mode"] == "or_fallback"
    assert fallback["items"][0]["title"] == "datetime"
    exact = MpReferenceSearch(tmp_path).search("csv function")
    assert exact["match_mode"] == "and"
    assert exact["items"][0]["title"] == "csv"
    empty = MpReferenceSearch(tmp_path).search(" ")
    assert empty["ok"] is False and empty["error"] == "mp_reference_query_empty"


def test_reference_unavailable_is_distinct_from_an_empty_match(tmp_path: Path) -> None:
    missing = MpReferenceSearch(tmp_path / "missing").search("csv")
    assert missing["ok"] is False
    assert missing["error"] == "mp_reference_unavailable"
    assert missing["items"] == []
