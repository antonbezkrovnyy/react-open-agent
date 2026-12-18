"""Pure construction of the complete deterministic bilingual taxonomy search corpus."""

import json
import re

from parser_agent.domain.models.primitives import canonical_hash
from taxonomy_agent.domain.models.search import TaxonomyDocument, TaxonomyDocumentKind
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot


_CURATED_FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "time": ("Event timestamp in UTC", ("timestamp", "event time", "datetime", "utc time")),
    "id": ("Normalization rule identifier", ("event identifier", "rule id", "normalization id")),
    "event_src.vendor": ("Vendor of the event source", ("vendor", "source vendor", "manufacturer")),
    "event_src.title": ("Product or application title of the event source", ("product", "source title", "application")),
    "event_src.category": ("Category of the event source", ("source category", "product category")),
    "action": ("Action performed or observed", ("event action", "operation", "verdict")),
    "object": ("Object affected by the event", ("event object", "target object")),
    "status": ("Outcome of the described action, not the fate of its object", ("action result", "event status", "outcome")),
    "importance": ("Security importance derived from event meaning and severity", ("priority", "event importance")),
    "category.generic": ("Top level of the event category hierarchy", ("event category", "generic category")),
    "category.high": ("Branch of the event category hierarchy", ("event category branch", "high category")),
    "category.low": ("Specific leaf of the event category hierarchy", ("event category leaf", "low category")),
    "subject": ("Actor that performed the event action", ("event actor", "rule subject")),
    "subject.name": ("Name of the actor that performed the action", ("subject name", "rule name", "acl name")),
    "event_src.rule": ("Rule, service or application that logged the event", ("logging rule", "event source rule")),
    "event_src.subsys": ("Subsystem of the event source", ("source subsystem", "application subsystem")),
    "tcp_flag": ("TCP flags associated with the network event", ("tcp flags", "flags")),
    "src.ip": ("Source IP address", ("source ip", "source address", "client ip")),
    "src.port": ("Source network port", ("source port", "client port", "peer port")),
    "dst.ip": ("Destination IP address", ("destination ip", "destination address", "server ip")),
    "dst.port": ("Destination network port", ("destination port", "server port", "peer endpoint")),
    "event_src.ip": ("IP address of the event source", ("event source ip", "observer ip", "reporting device ip")),
    "event_src.hostname": ("Hostname of the event source", ("event source hostname", "observer hostname", "device hostname")),
    "protocol": ("Network protocol", ("network protocol", "transport protocol", "ip protocol")),
    "direction": ("Network traffic direction", ("traffic direction", "connection direction")),
    "interface": ("Network interface name", ("network interface", "source interface")),
    "msgid": ("Vendor message identifier", ("message id", "event message id", "numeric message identifier")),
}


def _fallback(name: str) -> str:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    text = re.sub(r"([A-Za-z])([0-9])", r"\1 \2", text)
    return re.sub(r"[^A-Za-z0-9]+", " ", text).strip() or name


def _english(name: str, field_name: str | None = None) -> tuple[str, list[str]]:
    fallback = _fallback(name)
    curated = _CURATED_FIELDS.get(field_name or "")
    if curated is None:
        return fallback, [fallback]
    description, aliases = curated
    return description, list(dict.fromkeys([*aliases, fallback]))


def _document(
    identifier: str,
    kind: TaxonomyDocumentKind,
    name: str,
    description: str,
    description_en: str,
    aliases: list[str],
    metadata: dict[str, object],
) -> TaxonomyDocument:
    text = json.dumps(
        {
            "id": identifier,
            "kind": kind,
            "name": name,
            "description": description,
            "description_en": description_en,
            "aliases": aliases,
            "metadata": metadata,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return TaxonomyDocument(
        id=identifier,
        kind=kind,
        name=name,
        description=description,
        description_en=description_en,
        aliases=aliases,
        metadata=metadata,
        text=text,
        content_hash=canonical_hash(text),
    )


def build_taxonomy_documents(snapshot: TaxonomySnapshot) -> tuple[TaxonomyDocument, ...]:
    """Build all 666 field/value/category documents with RU and deterministic EN text."""
    documents = []
    for field in snapshot.fields:
        description_en, aliases = _english(field.name, field.name)
        documents.append(_document(
            f"field:{field.name}",
            "field",
            field.name,
            field.description,
            description_en,
            aliases,
            {
                "name": field.name,
                "field_type": field.field_type,
                "required": field.required,
                "automatic": field.automatic,
            },
        ))
    for item in snapshot.values:
        description_en, aliases = _english(item.value)
        documents.append(_document(
            f"value:{item.field}:{item.value}",
            "value",
            item.value,
            item.description,
            description_en,
            aliases,
            {"field": item.field, "value": item.value},
        ))
    for category in snapshot.categories:
        hierarchy = [part for part in (category.generic, category.high, category.low) if part]
        name = "/".join(hierarchy)
        description_en, aliases = _english(name)
        documents.append(_document(
            f"category:{name}",
            "category",
            name,
            category.description,
            description_en,
            aliases,
            {"generic": category.generic, "high": category.high, "low": category.low},
        ))
    return tuple(sorted(documents, key=lambda item: item.id))
