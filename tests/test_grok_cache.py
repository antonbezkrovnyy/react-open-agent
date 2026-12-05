import grok


def test_compile_grok_is_cached_and_definition_aware(monkeypatch):
    grok._compile_grok_cached.cache_clear()
    calls = []
    original_compile = grok.regex.compile

    def counted_compile(pattern):
        calls.append(pattern)
        return original_compile(pattern)

    monkeypatch.setattr(grok.regex, "compile", counted_compile)
    try:
        definitions = {"NUMBER": r"\d+"}
        first = grok.compile_grok("%{NUMBER:value}", definitions)
        second = grok.compile_grok("%{NUMBER:value}", definitions)
        assert first is second
        assert len(calls) == 1

        changed = grok.compile_grok("%{NUMBER:value}", {"NUMBER": r"[A-Z]+"})
        assert changed.fullmatch("ABC")
        assert not changed.fullmatch("123")
        assert len(calls) == 2
    finally:
        grok._compile_grok_cached.cache_clear()
