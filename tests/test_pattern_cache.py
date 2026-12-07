from parser_registry.engine.matchers import atoms 


def test_compile_pattern_is_cached_and_definition_aware(monkeypatch):
    atoms._compile_pattern_cached.cache_clear()
    calls = []
    original_compile = atoms.regex.compile

    def counted_compile(pattern):
        calls.append(pattern)
        return original_compile(pattern)

    monkeypatch.setattr(atoms.regex, "compile", counted_compile)
    try:
        definitions = {"NUMBER": r"\d+"}
        first = atoms.compile_pattern("%{NUMBER:value}", definitions)
        second = atoms.compile_pattern("%{NUMBER:value}", definitions)
        assert first is second
        assert len(calls) == 1

        changed = atoms.compile_pattern("%{NUMBER:value}", {"NUMBER": r"[A-Z]+"})
        assert changed.fullmatch("ABC")
        assert not changed.fullmatch("123")
        assert len(calls) == 2
    finally:
        atoms._compile_pattern_cached.cache_clear()
