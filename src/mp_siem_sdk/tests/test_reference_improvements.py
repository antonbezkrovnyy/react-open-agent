import hashlib
import json
from pathlib import Path

import pytest

from mp_siem_sdk import MpReferenceSearch


def write_reference(tmp_path: Path, rows: list[tuple[str, str, list[str], str]]) -> None:
    documents = []
    for document_id, title, section, content in rows:
        relative = f"pages/{document_id}.md"
        page = tmp_path / relative
        page.parent.mkdir(exist_ok=True)
        page.write_text(content, encoding="utf-8")
        documents.append({
            "id": document_id,
            "reuseid": None,
            "title": title,
            "section_path": section,
            "url": f"https://example/{document_id}",
            "api_url": f"https://example/api/{document_id}",
            "raw": f"raw/{document_id}.json",
            "markdown": relative,
            "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            "content_bytes": len(content.encode("utf-8")),
            "ok": True,
            "error": None,
        })
    (tmp_path / "manifest.json").write_text(json.dumps({"documents": documents}), encoding="utf-8")


def test_get_page_has_exact_unicode_offsets_and_pagination(tmp_path: Path) -> None:
    content = "αβ🙂" + "0123456789" * 30
    write_reference(tmp_path, [("unicode", "Unicode", ["Reference"], content)])
    reference = MpReferenceSearch(tmp_path)
    first = reference.get_page("unicode", offset=2, limit_chars=100)
    assert first["ok"]
    assert first["content"] == content[2:102]
    assert first["offset"] == 2
    assert first["returned_chars"] == 100
    assert first["total_chars"] == len(content)
    assert first["next_offset"] == 102
    assert first["previous_offset"] == 0
    assert first["has_more"] and first["truncated"]

    second = reference.get_page("pages/unicode.md", offset=first["next_offset"], limit_chars=500)
    assert second["content"] == content[102:]
    assert second["next_offset"] is None
    assert not second["has_more"]
    beyond = reference.get_page("unicode", offset=10_000)
    assert beyond["offset"] == len(content)
    assert beyond["content"] == ""
    assert reference.get_page("unicode", offset=-1)["error"] == "mp_reference_invalid_offset"
    assert reference.get_page("missing")["error"] == "mp_reference_page_not_found"


def test_snippet_clamp_and_offsets_reference_original_content(tmp_path: Path) -> None:
    prefix = "prefix " * 40
    content = prefix + "datetime keeps offsets " + "suffix " * 40
    write_reference(tmp_path, [("time", "Time", ["Reference"], content)])
    found = MpReferenceSearch(tmp_path).search("datetime", snippet_chars=1)
    item = found["items"][0]
    term_start = content.index("datetime")
    assert item["snippet_chars"] == 100
    assert len(item["snippet"]) <= 100
    assert item["snippet_start"] <= term_start < item["snippet_end"]
    assert item["snippet"] == " ".join(content[item["snippet_start"]:item["snippet_end"]].split())
    assert item["snippet_truncated"]


def test_search_result_pagination_and_token_boundaries(tmp_path: Path) -> None:
    write_reference(tmp_path, [
        ("1", "Alpha", ["Reference"], "csv splits values"),
        ("2", "Beta", ["Reference"], "csv parses values"),
        ("3", "Gamma", ["Reference"], "scsv csvparser are different words"),
    ])
    reference = MpReferenceSearch(tmp_path)
    first = reference.search("csv", limit=1)
    assert first["total"] == 2
    assert first["next_offset"] == 1
    assert first["has_more"]
    second = reference.search("csv", limit=1, offset=first["next_offset"])
    assert second["items"][0]["id"] != first["items"][0]["id"]
    assert second["next_offset"] is None
    assert reference.search("csv", offset=-1)["error"] == "mp_reference_invalid_offset"


def test_exact_title_and_section_receive_ranking_boosts(tmp_path: Path) -> None:
    write_reference(tmp_path, [
        ("body", "Other", ["Reference"], "datetime " * 30),
        ("title", "Datetime", ["Reference"], "short documentation"),
        ("section", "Other section", ["Reference", "Canonical Timestamp"], "short documentation"),
        ("section-body", "Another", ["Reference"], "canonical timestamp " * 30),
    ])
    reference = MpReferenceSearch(tmp_path)
    by_title = reference.search("datetime")
    assert by_title["items"][0]["id"] == "title"
    by_section = reference.search("canonical timestamp")
    assert by_section["match_mode"] == "and"
    assert by_section["items"][0]["id"] == "section"
    assert by_section["provider_mode"] == "lexical"


def test_manifest_and_document_reads_are_cached_without_exposing_mutable_state(tmp_path: Path) -> None:
    write_reference(tmp_path, [("cached", "Cached", ["Reference", "Original"], "unique token body")])
    reference = MpReferenceSearch(tmp_path)
    first = reference.search("unique")
    first["items"][0]["section_path"].append("caller mutation")
    first["items"][0]["snippet"] = "caller mutation"

    original_open = Path.open
    original_read_text = Path.read_text
    document_opens = 0
    manifest_reads = 0

    def counted_open(self, *args, **kwargs):
        nonlocal document_opens
        if self.name == "cached.md":
            document_opens += 1
        return original_open(self, *args, **kwargs)

    def counted_read_text(self, *args, **kwargs):
        nonlocal manifest_reads
        if self.name == "manifest.json":
            manifest_reads += 1
        return original_read_text(self, *args, **kwargs)

    import unittest.mock

    with unittest.mock.patch.object(Path, "open", counted_open), unittest.mock.patch.object(
        Path, "read_text", counted_read_text
    ):
        second = reference.search("unique")
        page = reference.get_page("cached")
    assert document_opens == 0
    assert manifest_reads == 0
    assert second["items"][0]["section_path"] == ["Reference", "Original"]
    assert second["items"][0]["snippet"] != "caller mutation"
    assert page["content"] == "unique token body"


def test_changed_document_hash_and_path_traversal_are_not_trusted(tmp_path: Path) -> None:
    write_reference(tmp_path, [("doc", "Document", ["Reference"], "original token")])
    (tmp_path / "pages" / "doc.md").write_text("changed! token", encoding="utf-8")
    reference = MpReferenceSearch(tmp_path)
    found = reference.search("token")
    assert found["items"] == []
    assert found["warnings"] == ["doc:mp_reference_document_changed"]
    assert reference.get_page("doc")["error"] == "mp_reference_document_changed"

    manifest_path = tmp_path / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["documents"][0]["markdown"] = "../outside.md"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    reference = MpReferenceSearch(tmp_path)
    escaped = reference.search("outside")
    assert escaped["items"] == []
    assert escaped["warnings"] == ["doc:mp_reference_invalid_page"]
    assert reference.get_page("doc")["error"] == "mp_reference_invalid_page"


def test_document_size_utf8_and_availability_fail_closed(tmp_path: Path) -> None:
    write_reference(tmp_path, [("doc", "Document", ["Reference"], "token")])
    oversized = MpReferenceSearch(tmp_path, max_document_bytes=3)
    found = oversized.search("token")
    assert found["items"] == []
    assert found["warnings"] == ["doc:mp_reference_document_too_large"]
    assert oversized.get_page("doc")["error"] == "mp_reference_document_too_large"

    page = tmp_path / "pages" / "doc.md"
    page.write_bytes(b"\xff")
    reference = MpReferenceSearch(tmp_path)
    invalid = reference.search("token")
    assert invalid["items"] == []
    assert invalid["warnings"] == ["doc:mp_reference_document_invalid"]
    assert reference.get_page("doc")["error"] == "mp_reference_document_invalid"

    page.unlink()
    assert MpReferenceSearch(tmp_path).get_page("doc")["error"] == "mp_reference_document_unavailable"


def test_reference_cache_configuration_is_validated(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="mp_reference_config_invalid"):
        MpReferenceSearch(tmp_path, document_cache_entries=-1)


def test_malformed_manifest_returns_typed_error(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text("[]", encoding="utf-8")
    reference = MpReferenceSearch(tmp_path)
    assert reference.search("anything")["error"] == "mp_reference_invalid_manifest"
    assert reference.get_page("anything")["error"] == "mp_reference_invalid_manifest"
