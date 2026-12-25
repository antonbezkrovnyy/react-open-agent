import pytest

from parser_agent.domain.models.errors import explain_error
from parser_agent.engine.matchers import tree as tree_matcher
from parser_agent.engine import build_snapshot, execute_component, pattern_example_issues
from parser_agent.domain import Atom, Composite, EvidenceCase, FieldSpec, Literal, ParserDefinition, make_layer


def tree_snapshot():
    return build_snapshot(
        literals=[
            Literal(
                name="ACTION",
                values=["denied", "permitted"],
                description="Exact action values",
                negative_examples=["allow"],
            ),
            Literal(
                name="SPACE",
                values=[" "],
                description="One space",
                negative_examples=["\t"],
            ),
        ],
        atoms=[Atom(
            name="COUNT",
            pattern=r"[0-9]{1,3}",
            description="One to three digits",
            positive_examples=["1", "12"],
            negative_examples=["x", ""],
        )],
        composites=[Composite(
            name="ACTION_ENTRY",
            pattern="%{ACTION:action}(?:%{SPACE}%{COUNT:count})?",
            description="Action with optional numeric count",
            positive_examples=["denied", "denied 12"],
            negative_examples=["denied X 12", "denied 12 extra"],
        )],
    )


def test_tree_sequence_optional_and_nested_references():
    snapshot = tree_snapshot()
    plain = execute_component(snapshot, "ACTION_ENTRY", "denied")
    counted = execute_component(snapshot, "ACTION_ENTRY", "denied 12")
    assert plain["ok"] is True
    assert plain["captures"] == {"action": "denied"}
    assert counted["ok"] is True
    assert counted["captures"] == {"action": "denied", "count": "12"}
    assert execute_component(snapshot, "ACTION_ENTRY", "deniedX")["ok"] is False

    nested = build_snapshot(
        literals=snapshot.literals,
        atoms=snapshot.atoms,
        composites=[
            *snapshot.composites,
            Composite(
                name="ACTION_ONLY",
                pattern="%{ACTION:action}",
                description="Nested action reference",
                positive_examples=["denied"],
                negative_examples=["allow"],
            ),
            Composite(
                name="NESTED_ENTRY",
                pattern="%{ACTION_ONLY}%{SPACE}%{COUNT:count}",
                description="Nested action and count",
                positive_examples=["denied 12"],
                negative_examples=["denied X"],
            ),
        ],
    )
    result = execute_component(nested, "NESTED_ENTRY", "denied 12")
    assert result["ok"] is True
    assert result["captures"] == {"action": "denied", "count": "12"}


def test_tree_probe_rejects_multiple_prefix_candidates():
    snapshot = tree_snapshot()
    result = execute_component(snapshot, "ACTION_ENTRY", "denied 12 extra", mode="probe")
    assert result["ok"] is False
    assert result["error"] == "ambiguous_probe"
    assert explain_error(result["error"]).recovery


def test_tree_localizes_unexpected_middle_and_suffix():
    snapshot = tree_snapshot()
    middle = execute_component(snapshot, "ACTION_ENTRY", "denied X 12")
    assert middle["ok"] is False
    assert middle["matched_prefix"] == "denied "
    assert middle["remaining_input"] == "X 12"
    assert middle["failing_path"][-1] == "COUNT"
    assert middle["confidence"] == "confirmed"

    suffix = execute_component(snapshot, "ACTION_ENTRY", "denied 12 extra")
    assert suffix["ok"] is False
    assert suffix["matched_prefix"] == "denied 12"
    assert suffix["remaining_input"] == " extra"
    assert suffix["confidence"] == "confirmed"


def test_validation_example_contains_tree_failure_diagnosis():
    snapshot = tree_snapshot()
    issues = pattern_example_issues(snapshot, "ACTION_ENTRY", ["denied X 12"], [])
    assert issues[0]["failing_path"][-1] == "COUNT"
    assert issues[0]["remaining_input"] == "X 12"
    assert issues[0]["matched_prefix"] == "denied "


def test_tree_rejects_ambiguous_parse():
    snapshot = build_snapshot(
        literals=[Literal(
            name="ACTION",
            values=["denied"],
            description="Exact action",
            negative_examples=["allow"],
        )],
        composites=[
            Composite(
                name="LEFT",
                pattern="%{ACTION:action}",
                description="Left branch",
                positive_examples=["denied"],
                negative_examples=["allow"],
            ),
            Composite(
                name="RIGHT",
                pattern="%{ACTION:action}",
                description="Right branch",
                positive_examples=["denied"],
                negative_examples=["allow"],
            ),
            Composite(
                name="AMBIGUOUS",
                pattern="(?:%{LEFT}|%{RIGHT})",
                description="Overlapping alternatives",
                positive_examples=["denied"],
                negative_examples=["allow"],
            ),
        ],
    )
    result = execute_component(snapshot, "AMBIGUOUS", "denied")
    assert result["ok"] is False
    assert result["error"] == "ambiguous_parse"


def test_tree_bounded_repetition_and_empty_match_rejection():
    snapshot = build_snapshot(
        literals=[Literal(
            name="SPACE",
            values=[" "],
            description="One space",
            negative_examples=["\t"],
        )],
        atoms=[Atom(
            name="DIGIT",
            pattern=r"[0-9]",
            description="One digit",
            positive_examples=["1"],
            negative_examples=["x"],
        )],
        composites=[
            Composite(
                name="DIGITS",
                pattern="%{DIGIT}{2,3}",
                description="Two or three digits",
                positive_examples=["12", "123"],
                negative_examples=["1", "1234"],
            ),
            Composite(
                name="MAYBE_SPACE",
                pattern="%{SPACE}?",
                description="Optional space",
                positive_examples=[" "],
                negative_examples=["\t"],
            ),
        ],
    )
    assert execute_component(snapshot, "DIGITS", "12")["ok"] is True
    assert execute_component(snapshot, "DIGITS", "123")["ok"] is True
    mismatch = execute_component(snapshot, "DIGITS", "1")
    assert mismatch["ok"] is False
    assert mismatch["error"] == "composite_mismatch"  # базовый код отказа композита
    assert execute_component(snapshot, "DIGITS", "1234")["ok"] is False
    assert execute_component(snapshot, "MAYBE_SPACE", "")["error"] == "empty_match"
    assert explain_error("empty_match").recovery


def test_tree_rejects_raw_fragments_and_legacy_references():
    literal = Literal(
        name="ACTION",
        values=["denied"],
        description="Exact action",
        negative_examples=["allow"],
    )
    with pytest.raises(ValueError, match="invalid_tree_dsl:raw_lexical_fragment_at.*Literal"):
        build_snapshot(
            literals=[literal],
            composites=[Composite(
                name="INVALID",
                pattern="%{ACTION} denied",
                description="Invalid raw fragment",
                positive_examples=["denied"],
                negative_examples=["allow"],
            )],
        )



def test_tree_parser_passes_validation_and_postgres_publication(postgres_registry):
    snapshot = build_snapshot(
        tree_snapshot(),
        parsers=[ParserDefinition(
            parser_id="test.tree_action",
            family="test",
            layers=[make_layer(id="root", composite="ACTION_ENTRY")],
            required_fields=["action"],
            record_schema=[
                FieldSpec(name="action", source="$.action", description="Extracted action"),
                FieldSpec(name="count", source="$.count", required=False, type="integer", description="Optional count"),
            ],
            evidence=[
                EvidenceCase(raw="denied", expected={"action": "denied"}),
                EvidenceCase(raw="denied 12", expected={"action": "denied", "count": "12"}),
            ],
            negative_evidence=["denied X 12", "denied 12 extra"],
            description="Tree parser with optional count",
        )],
        family_descriptions={"test": "Tree parser integration"},
    )
    from parser_agent.engine import dispatch, validate_snapshot
    report = validate_snapshot(snapshot)
    assert report["ok"] is True
    assert report["issues"] == []
    assert report["evidence"] == 2
    assert all(scope["ok"] for scope in report["scopes"].values())
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["ok"] is True
    active = postgres_registry.load_active()
    assert dispatch(active, "denied 12")["status"] == "covered"


def test_tree_capture_collision_and_resource_limit():
    snapshot = tree_snapshot()
    colliding = build_snapshot(
        literals=snapshot.literals,
        atoms=snapshot.atoms,
        composites=[
            Composite(
                name="ACTION_ONLY",
                pattern="%{ACTION:action}",
                description="Action reference",
                positive_examples=["denied"],
                negative_examples=["allow"],
            ),
            Composite(
                name="TWO_ACTIONS",
                pattern="%{ACTION_ONLY}%{SPACE}%{ACTION_ONLY}",
                description="Two actions with the same capture name",
                positive_examples=["denied denied"],
                negative_examples=["denied permitted"],
            ),
        ],
    )
    result = execute_component(colliding, "TWO_ACTIONS", "denied permitted")
    assert result["ok"] is False
    assert result["error"].startswith("capture_collision:action")

    components = {
        item.name: item
        for item in [*snapshot.literals, *snapshot.atoms, *snapshot.composites]
    }
    from parser_agent.engine import definitions
    limited = tree_matcher.execute_composite(
        "ACTION_ENTRY",
        "denied",
        components,
        definitions(snapshot),
        max_steps=1,
    )
    assert limited["ok"] is False
    assert limited["error"] == "resource_limit:max_parse_steps"


def test_leaf_ends_memoized_without_changing_matches_or_step_accounting():
    import regex

    from parser_agent.engine.matchers import tree as tree_module

    tree_module._ENDS_CACHE.clear()

    class CountingPattern:
        # оборотка, по которой видно, что тёплый проход не зовёт fullmatch
        def __init__(self, inner):
            self.inner = inner
            self.pattern = inner.pattern
            self.calls = 0

        def fullmatch(self, value, timeout=None):
            self.calls += 1
            return self.inner.fullmatch(value, timeout=timeout)

    source = "123/456 x"
    first = CountingPattern(regex.compile(r"[0-9]{1,3}"))
    executor_a = tree_module.Executor(source, {}, {}, 10_000, 1000, 1000, 5)
    ends_a = executor_a.leaf_ends(first, 0)
    second = CountingPattern(regex.compile(r"[0-9]{1,3}"))
    executor_b = tree_module.Executor(source, {}, {}, 10_000, 1000, 1000, 5)
    ends_b = executor_b.leaf_ends(second, 0)
    assert ends_a == ends_b == (1, 2, 3)
    assert first.calls == len(source)  # холодный: по одной пробе на каждый срез
    assert second.calls == 0  # тёплый: ни одной пробы regex'ом
    assert executor_b.steps == executor_a.steps  # учёт попыток идентичен
