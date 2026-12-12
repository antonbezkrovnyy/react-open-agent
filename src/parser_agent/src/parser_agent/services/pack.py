from datetime import datetime, timezone

import yaml

from parser_agent.domain.models import RegistrySnapshot
from parser_agent.domain.models.primitives import canonical_hash


PACK_FORMAT = "parser-pack-v1"
BLOCK_FIELDS = {"pattern", "raw", "description", "summary", "resolution", "essence", "reason", "log_description"}


class BlockString(str):
    pass


class PackDumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def represent_block_string(dumper: PackDumper, value: BlockString):
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|")


PackDumper.add_representer(BlockString, represent_block_string)


def prepare_yaml(value, key: str = ""):
    if isinstance(value, dict):
        return {name: prepare_yaml(item, name) for name, item in value.items()}
    if isinstance(value, list):
        return [prepare_yaml(item, key) for item in value]
    if key in BLOCK_FIELDS and isinstance(value, str) and value:
        return BlockString(value)
    return value


def export_pack(
    snapshot: RegistrySnapshot,
    research_records: list,
    feedback: list[dict],
    parser_id: str | None = None,
    family: str | None = None,
) -> str | None:
    if (parser_id is None) == (family is None):
        return None
    if parser_id is not None:
        selected_parsers = [item for item in snapshot.parsers if item.parser_id == parser_id]
        mode = "parser"
        selection = parser_id
    else:
        selected_parsers = [item for item in snapshot.parsers if item.family == family]
        mode = "family"
        selection = family
    if not selected_parsers:
        return None

    components = {item.name: item for item in [*snapshot.literals, *snapshot.atoms, *snapshot.composites]}
    selected_components = set()
    pending = [layer.composite for parser in selected_parsers for layer in parser.layers if layer.composite]
    while pending:
        name = pending.pop()
        if name in selected_components:
            continue
        selected_components.add(name)
        pending.extend(getattr(components[name], "dependencies", {}))

    parser_ids = {parser.parser_id for parser in selected_parsers}
    raw_values = {case.raw for parser in selected_parsers for case in parser.evidence}
    raw_values.update(raw for parser in selected_parsers for raw in parser.negative_evidence)
    source = {"release": snapshot.version, "content_hash": snapshot.content_hash()}
    source[mode] = selection
    body = {
        "registry_format": "bricks-v1",
        "source": source,
        "selection": {"mode": mode, "parser_id" if parser_id is not None else "family": selection},
        "family_descriptions": {selected_parsers[0].family: snapshot.family_descriptions.get(selected_parsers[0].family, selected_parsers[0].description)},
        "literals": [item.model_dump(mode="json") for item in snapshot.literals if item.name in selected_components],
        "atoms": [item.model_dump(mode="json") for item in snapshot.atoms if item.name in selected_components],
        "composites": [item.model_dump(mode="json") for item in snapshot.composites if item.name in selected_components],
        "parsers": [parser.model_dump(mode="json") for parser in selected_parsers],
        "research": [{
            "source_id": record.id,
            "created_at": record.created_at,
            "response": record.response,
            "report": record.report,
        } for record in research_records if record.response.get("parser_id") in parser_ids],
        "feedback": [item for item in feedback if any(parser_id in item.get("summary", "") for parser_id in parser_ids) or raw_values.intersection(item.get("evidence", []))],
    }
    pack_hash = canonical_hash({"pack_format": PACK_FORMAT, **body})
    pack = {
        "pack_format": PACK_FORMAT,
        "created_at": datetime.now(timezone.utc).isoformat(),
        **body,
        "pack_hash": pack_hash,
    }
    return yaml.dump(
        prepare_yaml(pack),
        Dumper=PackDumper,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=120,
    )
