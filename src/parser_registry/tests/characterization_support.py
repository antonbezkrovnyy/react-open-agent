import json
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from parser_registry.engine import (
    build_snapshot,
    dispatch,
    ensure_near_miss_evidence,
    execute_parser,
    validate_snapshot,
)
from parser_registry.domain import (
    Atom,
    Composite,
    EvidenceCase,
    FieldSpec,
    Literal,
    ParserDefinition,
    SourceRef,    make_layer,
)


JSON_RAW = '{"event":{"payload":"denied"},"meta":{"format":"text"}}'
LITERAL_RAW = "permitted"
MISSING_ACTION_RAW = '{"event":{},"meta":{"format":"text"}}'
GOLDEN_ROOT = Path(__file__).resolve().parent / "fixtures" / "characterization"


def characterization_snapshot():
    json_parser = ParserDefinition(
        parser_id="test.json_dag",
        family="test.json",
        layers=[
            make_layer(id="json", source="$raw", kind="codec", codec="json", mode="probe"),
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
        ],
        required_fields=["action", "format"],
        record_schema=[
            FieldSpec(name="action", source="$.action", description="Observed action"),
            FieldSpec(name="format", source="$.format", description="Observed format"),
            FieldSpec(
                name="event",
                source="$.event",
                type="json",
                required=False,
                description="JSON event branch",
            ),
            FieldSpec(
                name="meta",
                source="$.meta",
                type="json",
                required=False,
                description="JSON metadata branch",
            ),
        ],
        evidence=[EvidenceCase(
            raw=JSON_RAW,
            expected={"action": "denied", "format": "text"},
        )],
        negative_evidence=[MISSING_ACTION_RAW],
        description="JSON probe with independent pattern branches",
    )
    literal_parser = ParserDefinition(
        parser_id="test.literal",
        family="test.literal",
        layers=[make_layer(id="action", composite="ACTION_VALUE")],
        required_fields=["action"],
        record_schema=[
            FieldSpec(name="action", source="$.action", description="Observed action"),
        ],
        evidence=[EvidenceCase(raw=LITERAL_RAW, expected={"action": LITERAL_RAW})],
        negative_evidence=["allow"],
        description="Exact literal parser",
    )
    return build_snapshot(
        literals=[Literal(
            name="ACTION",
            values=["denied", "permitted"],
            description="Exact action values",
            negative_examples=["allow"],
        )],
        atoms=[Atom(
            name="FORMAT_TOKEN",
            pattern="[a-z]+",
            description="Lowercase format token",
            positive_examples=["text"],
            negative_examples=["123"],
        )],
        composites=[
            Composite(
                name="ACTION_VALUE",
                syntax="regex",
                pattern="%{ACTION:action}",
                description="Captures an action",
                positive_examples=["denied", "permitted"],
                negative_examples=["allow"],
            ),
            Composite(
                name="FORMAT_VALUE",
                syntax="regex",
                pattern="%{FORMAT_TOKEN:format}",
                description="Captures a format",
                positive_examples=["text"],
                negative_examples=["123"],
            ),
        ],
        parsers=[json_parser, literal_parser],
        family_descriptions={
            "test.json": "JSON DAG characterization",
            "test.literal": "Literal characterization",
        },
    )


def runtime_cases():
    snapshot = characterization_snapshot()
    json_parser = next(item for item in snapshot.parsers if item.parser_id == "test.json_dag")
    literal_parser = next(item for item in snapshot.parsers if item.parser_id == "test.literal")
    duplicate = literal_parser.model_copy(update={"parser_id": "test.literal_duplicate"})
    ambiguous = snapshot.model_copy(update={"parsers": [*snapshot.parsers, duplicate]})
    without_near_miss = snapshot.model_copy(update={
        "parsers": [
            parser.model_copy(update={"negative_evidence": ["unrelated"]})
            for parser in snapshot.parsers
        ],
    })
    near_miss = ensure_near_miss_evidence(without_near_miss)
    return {
        "execute_success": execute_parser(snapshot, json_parser, JSON_RAW),
        "execute_invalid_json": execute_parser(snapshot, json_parser, "{"),
        "execute_missing_source": execute_parser(snapshot, json_parser, MISSING_ACTION_RAW),
        "dispatch_covered": dispatch(snapshot, JSON_RAW),
        "dispatch_ambiguous": dispatch(ambiguous, LITERAL_RAW),
        "dispatch_unknown": dispatch(snapshot, "unstructured"),
        "validate_snapshot": validate_snapshot(snapshot),
        "ensure_near_miss_evidence": near_miss.model_dump(mode="json"),
    }


def tool_cases():
    import parser_registry.agent.tools as registry_tools
    from parser_registry.services import runtime as registry_storage

    snapshot = characterization_snapshot()
    draft = {
        "draft_id": "draft-characterization",
        "base_release": 0,
        "status": "draft",
        "report": {},
        "snapshot": snapshot,
    }
    saved_draft = {
        "ok": True,
        "draft_id": "draft-characterization",
        "status": "draft",
        "base_release": 0,
    }
    with ExitStack() as stack:
        stack.enter_context(patch.object(registry_storage, "load_active", return_value=snapshot))
        stack.enter_context(patch.object(registry_storage, "get_draft", return_value=draft))
        stack.enter_context(patch.object(registry_storage, "save_draft", return_value=saved_draft))
        stack.enter_context(patch.object(
            registry_storage,
            "publish_draft",
            return_value={
                "ok": True,
                "draft_id": "draft-characterization",
                "version": 1,
                "status": "published",
            },
        ))
        stack.enter_context(patch.object(
            registry_storage,
            "report_feedback",
            return_value={
                "ok": True,
                "id": 7,
                "blocking": True,
                "agent": "parser",
                "target_agent": "",
            },
        ))
        stack.enter_context(patch.object(
            registry_tools,
            "searxng_search",
            return_value={"ok": True, "query": "vendor message-id", "count": 0, "results": []},
        ))
        return {
            "inspect": registry_tools.inspect.invoke({"raw": JSON_RAW}),
            "web_search": registry_tools.web_search.invoke({"query": "vendor message-id"}),
            "execute": registry_tools.execute.invoke({
                "raw": JSON_RAW,
                "parser_id": "test.json_dag",
            }),
            "save_draft": registry_tools.save_draft.invoke({}),
            "validate_draft": registry_tools.validate_draft.invoke({
                "draft_id": "draft-characterization",
                "scope": "release",
            }),
            "publish_draft": registry_tools.publish_draft.invoke({
                "draft_id": "draft-characterization",
            }),
            "feedback": registry_tools.feedback.invoke({
                "action": "report",
                "category": "missing_evidence",
                "summary": "Characterization feedback",
                "blocking": True,
            }),
        }


def write_goldens():
    GOLDEN_ROOT.mkdir(parents=True, exist_ok=True)
    for name, payload in (("runtime", runtime_cases()), ("tools", tool_cases())):
        (GOLDEN_ROOT / f"{name}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    write_goldens()
