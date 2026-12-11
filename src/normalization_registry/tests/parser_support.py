from parser_registry.domain import (
    Composite,
    EvidenceCase,
    FieldSpec,
    Literal,
    ParserDefinition,
    SourceRef,
    make_layer,
)
from parser_registry.engine import build_snapshot


RAW = '{"event":{"payload":"denied"},"meta":{"format":"text"}}'


def dag_snapshot(layers=None):
    parser = ParserDefinition(
        parser_id="test.json_dag",
        family="test",
        layers=layers or [
            make_layer(
                id="action",
                source=SourceRef(layer="json", path="/event/payload"),
                composite="ACTION_VALUE",
            ),
            make_layer(
                id="format",
                source=SourceRef(layer="json", path="/meta/format"),
                composite="FORMAT_VALUE",
            ),
            make_layer(id="json", source="$raw", kind="codec", codec="json"),
        ],
        required_fields=["action", "format"],
        record_schema=[
            FieldSpec(name="action", source="$.action", description="Extracted action"),
            FieldSpec(name="format", source="$.format", description="Extracted format"),
            FieldSpec(name="event", source="$.event", type="json", required=False, description="JSON event branch"),
            FieldSpec(name="meta", source="$.meta", type="json", required=False, description="JSON metadata branch"),
        ],
        evidence=[EvidenceCase(raw=RAW, expected={"action": "denied", "format": "text"})],
        negative_evidence=['{"event":{},"meta":{"format":"text"}}'],
        description="JSON root with two independent pattern branches",
    )
    return build_snapshot(
        literals=[
            Literal(
                name="ACTION",
                values=["denied", "permitted"],
                description="Exact action values",
                negative_examples=["allow"],
            ),
            Literal(
                name="TEXT",
                values=["text"],
                description="Exact text format marker",
                negative_examples=["xml"],
            ),
        ],
        composites=[
            Composite(
                name="ACTION_VALUE",
                syntax="regex",
                pattern="%{ACTION:action}",
                description="Captures action value",
                positive_examples=["denied"],
                negative_examples=["allow"],
            ),
            Composite(
                name="FORMAT_VALUE",
                syntax="regex",
                pattern="%{TEXT:format}",
                description="Captures format value",
                positive_examples=["text"],
                negative_examples=["xml"],
            ),
        ],
        parsers=[parser],
        family_descriptions={"test": "Layer DAG tests"},
    )
