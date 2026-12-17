"""Pure construction of the complete deterministic taxonomy search corpus."""

import json

from parser_agent.domain.models.primitives import canonical_hash
from taxonomy_agent.domain.models.search import TaxonomyDocument, TaxonomyDocumentKind
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot


def _document(
    identifier: str,
    kind: TaxonomyDocumentKind,
    name: str,
    description: str,
    metadata: dict[str, object],
) -> TaxonomyDocument:
    text = json.dumps(
        {
            "id": identifier,
            "kind": kind,
            "name": name,
            "description": description,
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
        metadata=metadata,
        text=text,
        content_hash=canonical_hash(text),
    )


def build_taxonomy_documents(snapshot: TaxonomySnapshot) -> tuple[TaxonomyDocument, ...]:
    """Build all field/value/category documents in stable identifier order."""
    documents = [
        _document(
            f"field:{field.name}",
            "field",
            field.name,
            field.description,
            {
                "name": field.name,
                "field_type": field.field_type,
                "required": field.required,
                "automatic": field.automatic,
            },
        )
        for field in snapshot.fields
    ]
    documents.extend(
        _document(
            f"value:{item.field}:{item.value}",
            "value",
            item.value,
            item.description,
            {"field": item.field, "value": item.value},
        )
        for item in snapshot.values
    )
    for category in snapshot.categories:
        hierarchy = [part for part in (category.generic, category.high, category.low) if part]
        name = "/".join(hierarchy)
        documents.append(_document(
            f"category:{name}",
            "category",
            name,
            category.description,
            {"generic": category.generic, "high": category.high, "low": category.low},
        ))
    return tuple(sorted(documents, key=lambda item: item.id))
