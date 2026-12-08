import pytest

from parser_registry.engine.pipeline import (
    cef_unescape,
    json_resource_error,
    parse_cef,
    parse_cef_extension,
    parse_csv,
    parse_json,
    parse_kv,
    split_cef_header,
    try_parse,
)


# --- CEF -------------------------------------------------------------------

def test_cef_full_record():
    raw = "CEF:0|Security|ASA|9.1|106100|ACL denied|4|src=131.9.85.43 spt=14015 msg=denied tcp"
    result = parse_cef(raw)
    assert result["ok"] is True
    assert result["error"] is None
    assert result["residual"] == ""
    assert result["fields"]["cef_version"] == "0"
    assert result["fields"]["device_vendor"] == "Security"
    assert result["fields"]["signature_id"] == "106100"
    assert result["fields"]["severity"] == "4"
    assert result["fields"]["src"] == "131.9.85.43"
    assert result["fields"]["msg"] == "denied tcp"


def test_cef_header_escaping_and_failures():
    assert split_cef_header(r"CEF:0|a\|b|c|1|sig|name|3|x=1")[1] == r"a\|b"
    assert parse_cef("not-a-cef")["error"].startswith("invalid_cef_prefix")
    assert parse_cef("CEF:0|a|b")["error"].startswith("invalid_cef_header")
    assert parse_cef("CEF:|a|b|c|d|e|f|k=v")["error"].startswith("invalid_cef_version")
    assert parse_cef('CEF:0|a|b|c|d|e|f|k="open')["error"].startswith("invalid_cef_extension:unterminated_quoted_value")
    assert parse_cef("CEF:0|a|b|c|d|e|f|device_vendor=x")["error"].startswith("cef_field_collision")


def test_cef_extension_quoting_and_errors():
    fields = parse_cef_extension(r'key="value with spaces" num=42 escaped=a\=b')
    assert fields == {"key": "value with spaces", "num": "42", "escaped": "a=b"}
    with pytest.raises(ValueError, match="duplicate_extension_key"):
        parse_cef_extension("a=1 a=2")
    with pytest.raises(ValueError, match="invalid_extension_key_at"):
        parse_cef_extension("=1")
    with pytest.raises(ValueError, match="invalid_character_after_quoted_value"):
        parse_cef_extension('key="v"x')


def test_cef_unescape():
    assert cef_unescape(r"a\nb\\c\=d\|e") == "a\nb\\c=d|e"


# --- CSV -------------------------------------------------------------------

def test_csv_positional_and_labeled():
    positional = parse_csv("a,b", {})
    assert positional["fields"] == {"column_1": "a", "column_2": "b"}
    labeled = parse_csv("src=1.2.3.4,dst=5.6.7.8", {"label_separator": "="})
    assert labeled["fields"] == {"src": "1.2.3.4", "dst": "5.6.7.8"}
    assert labeled["evidence"] == {"columns": 2, "labeled_fields": 2, "positional_fields": 0}


def test_csv_names_prefix_and_stripping():
    assert parse_csv("1,2", {"field_names": ["a", "b"]})["fields"] == {"a": "1", "b": "2"}
    assert parse_csv("x,y", {"positional_prefix": "p_"})["fields"] == {"p_1": "x", "p_2": "y"}
    assert parse_csv("x,y", {"positional_names": {"2": "second"}})["fields"] == {"column_1": "x", "second": "y"}
    assert parse_csv(" a = 1 , b = 2 ", {"label_separator": "=", "strip_keys": True, "strip_values": True})["fields"] == {"a": "1", "b": "2"}


def test_csv_column_count_errors():
    assert parse_csv("a,b", {"expected_columns": 3})["error"].startswith("unexpected_columns")
    assert parse_csv("a,b", {"field_names": ["only"]})["error"].startswith("field_names_mismatch")


def test_csv_duplicate_policy():
    assert parse_csv("a=1,a=2", {"label_separator": "="})["error"].startswith("duplicate_field:a")
    assert parse_csv("a=1,a=2", {"label_separator": "=", "duplicate_policy": "first"})["fields"] == {"a": "1"}
    assert parse_csv("a=1,a=2", {"label_separator": "=", "duplicate_policy": "last"})["fields"] == {"a": "2"}


def test_csv_empty_keys_and_fields():
    assert parse_csv("=b", {"label_separator": "="})["error"].startswith("empty_csv_key")
    assert parse_csv("=b", {"label_separator": "=", "allow_empty_keys": True})["fields"][""] == "b"
    assert parse_csv("a,", {})["ok"] is True
    assert parse_csv("a,", {"allow_empty_fields": False})["error"].startswith("empty_csv_field")


def test_csv_label_separator_requires_labels_when_positionals_disabled():
    assert parse_csv("plain", {"label_separator": "=", "allow_positionals": False})["error"].startswith("missing_csv_label")


def test_csv_rejects_unknown_and_invalid_params():
    assert parse_csv("a", {"nope": 1})["error"].startswith("unsupported_params")
    assert parse_csv("a", {"delimiter": ";;"})["error"].startswith("invalid_param:delimiter")
    assert parse_csv("a", {"duplicate_policy": "keep"})["error"].startswith("invalid_param:duplicate_policy")
    assert parse_csv("", {})["error"] == "empty_csv_record"


# --- KV --------------------------------------------------------------------

def test_kv_defaults_and_custom_separators():
    result = parse_kv("a=1,b=2", {})
    assert result["fields"] == {"a": "1", "b": "2"}
    assert result["evidence"] == {"pairs": 2, "positional_fields": 0}
    custom = parse_kv("a:1;b:2", {"pair_separator": ";", "key_value_separator": ":"})
    assert custom["fields"] == {"a": "1", "b": "2"}


def test_kv_positionals_and_duplicates():
    assert parse_kv("a=1,bare", {})["error"].startswith("missing_kv_separator")
    positional = parse_kv("a=1,bare", {"allow_positionals": True})
    assert positional["fields"] == {"a": "1", "column_2": "bare"}
    assert positional["evidence"]["positional_fields"] == 1
    assert parse_kv("a=1,a=2", {})["error"].startswith("duplicate_field:a")
    assert parse_kv("a=1,a=2", {"duplicate_policy": "last"})["fields"] == {"a": "2"}


def test_kv_empty_values_and_expected_pairs():
    assert parse_kv("a=", {})["fields"] == {"a": ""}
    assert parse_kv("a=", {"allow_empty_values": False})["error"].startswith("empty_kv_value")
    assert parse_kv("=1", {})["error"].startswith("empty_kv_key")
    assert parse_kv("a=1", {"expected_pairs": 2})["error"].startswith("unexpected_pairs")
    assert parse_kv("", {})["error"] == "empty_kv_record"


# --- JSON ------------------------------------------------------------------

def test_json_codec_object_and_limits():
    ok = parse_json('{"a": 1}', {})
    assert ok["fields"] == {"a": 1}
    assert ok["evidence"] == {"fields": 1}
    assert parse_json("[1,2]", {})["error"] == "json_object_expected"
    assert parse_json("{", {})["error"].startswith("invalid_json")
    assert parse_json('{"a": {"b": {"c": 1}}}', {"max_depth": 2})["error"] == "resource_limit:max_json_depth"
    assert parse_json('{"a": 1, "b": 2}', {"max_fields": 1})["error"] == "resource_limit:max_json_fields"
    assert parse_json("{}", {"max_depth": 0})["error"] == "invalid_json_resource_limits"
    assert parse_json("{}", {"other": 1})["error"].startswith("unsupported_params")


def test_json_resource_error_is_pure():
    assert json_resource_error({"a": [1, 2]}) is None
    assert json_resource_error({"a": {"b": 1}}, max_depth=1) == "resource_limit:max_json_depth"
    assert json_resource_error({"a": 1, "b": 2}, max_fields=1) == "resource_limit:max_json_fields"


# --- try_parse -------------------------------------------------------------

def test_try_parse_dispatch_and_errors():
    regex = try_parse(
        "regex",
        "denied 12",
        {"pattern": "%{ACTION:action} %{COUNT:count}", "patterns": {"ACTION": "denied", "COUNT": r"\d+"}},
    )
    assert regex["ok"] is True
    assert regex["fields"] == {"action": "denied", "count": "12"}
    assert try_parse("regex", "x", {"pattern": "%{A}"})["error"].startswith("invalid_pattern_params")
    assert try_parse("regex", "x", {"pattern": 1, "patterns": {}})["error"].startswith("invalid_pattern_params")
    assert try_parse("cef", "x", {"p": 1})["error"].startswith("unsupported_params")
    assert try_parse("nope", "x")["error"].startswith("unsupported_codec")
    assert try_parse("json", '{"a":1}')["ok"] is True
    assert try_parse("csv", "a,b")["ok"] is True
    assert try_parse("kv", "a=1")["ok"] is True
