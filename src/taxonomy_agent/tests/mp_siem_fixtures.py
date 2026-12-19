"""Minimal, explicitly test-only MP 28.0 taxonomy and RuBackup AST fixtures."""

from taxonomy_agent.domain.models.mp_siem import (
    MpAssignment,
    MpCsvIndex,
    MpFieldRef,
    MpKeyLookup,
    MpKeyValueToken,
    MpSiemRule,
    MpSiemRuleVariant,
    MpSimpleToken,
    MpStaticCapture,
    MpStringLiteral,
    MpTextCapture,
    MpTextChoice,
    MpTextLiteral,
    MpTextTemplate,
    MpUntilToken,
    MpVariableRef,
)
from taxonomy_agent.domain.models.taxonomy import TaxonomyField, TaxonomySnapshot, TaxonomyValue


def field(name: str) -> MpFieldRef:
    return MpFieldRef(kind="field", name=name)


def variable(name: str) -> MpVariableRef:
    return MpVariableRef(kind="variable", name=name)


def string(value: str) -> MpStringLiteral:
    return MpStringLiteral(kind="string", value=value)


def lookup(key: str, variable_name: str = "kv") -> MpKeyLookup:
    return MpKeyLookup(kind="key_lookup", variable=variable(variable_name), key=string(key))


def capture(token: MpSimpleToken | MpUntilToken | MpKeyValueToken, target: str | None = None) -> MpTextCapture:
    destination = None
    if target is not None:
        destination = variable(target[1:]) if target.startswith("$") else field(target)
    return MpTextCapture(kind="capture", target=destination, token=token)


def rubackup_rule() -> MpSiemRule:
    """Return the exact AST represented by the canonical RuBackup 603 fixture."""
    return MpSiemRule(
        text=MpTextTemplate(parts=(
            MpTextChoice(kind="choice", options=(
                capture(MpSimpleToken(kind="IPV4"), "event_src.ip"),
                capture(MpSimpleToken(kind="IPV6"), "event_src.ip"),
                capture(MpSimpleToken(kind="HOSTNAME"), "event_src.hostname"),
            )),
            MpTextLiteral(kind="literal", text=" RuBackup: CEF:"),
            capture(MpSimpleToken(kind="NUMBER")),
            MpTextLiteral(kind="literal", text="|RuBackup|RuBackup|"),
            capture(MpUntilToken(kind="UNTIL", delimiter="|"), "$version"),
            MpStaticCapture(kind="static_capture", target=field("msgid"), value="603"),
            MpTextLiteral(kind="literal", text="|Pool group deleted|"),
            capture(MpSimpleToken(kind="NUMBER")),
            MpTextLiteral(kind="literal", text="|"),
            capture(MpKeyValueToken(
                kind="KEYVALUE",
                pair_separator=" ",
                key_separator="=",
                value_escape="",
            ), "$kv"),
        )),
        assignments=(
            MpAssignment(target=field("subject"), expression=string("account")),
            MpAssignment(target=field("action"), expression=string("remove")),
            MpAssignment(target=field("object"), expression=string("resource")),
            MpAssignment(target=field("status"), expression=string("success")),
            MpAssignment(target=field("subject.account.name"), expression=lookup("user")),
            MpAssignment(target=field("object.type"), expression=string("pool group")),
            MpAssignment(
                target=field("src.ip"),
                expression=MpCsvIndex(
                    kind="csv_index",
                    source=lookup("src"),
                    delimiter=string("/"),
                    escape=string(""),
                    index=0,
                ),
            ),
            MpAssignment(target=field("time"), expression=lookup("eventTime")),
            MpAssignment(target=field("importance"), expression=string("info")),
            MpAssignment(target=field("event_src.vendor"), expression=string("astra")),
            MpAssignment(target=field("event_src.title"), expression=string("rubackup")),
            MpAssignment(target=field("event_src.category"), expression=string("Backup server")),
            MpAssignment(
                target=field("id"),
                expression=string("PT_Astra_RuBackup_syslog_603_Pool_group_deleted"),
            ),
        ),
    )


def rubackup_variant(taxonomy: TaxonomySnapshot) -> MpSiemRuleVariant:
    """Pin the RuBackup AST to the supplied minimal or full 28.0 reference."""
    return MpSiemRuleVariant(
        target="mp_siem_28.0",
        syntax_version="28.0",
        taxonomy_reference_hash=taxonomy.content_hash,
        semantic_spec_hash="a" * 64,
        rule=rubackup_rule(),
    )


def minimal_mp28_taxonomy() -> TaxonomySnapshot:
    """Build a deliberately minimal 28.0 test snapshot, independent of the full artifact."""
    required = {
        "time": "DateTime",
        "id": "String",
        "event_src.vendor": "String",
        "event_src.title": "String",
        "event_src.category": "Enum",
        "action": "Enum",
        "object": "Enum",
        "status": "Enum",
        "importance": "Enum",
    }
    optional = {
        "subject": "Enum",
        "subject.account.name": "String",
        "object.type": "String",
        "src.ip": "IPAddress",
        "msgid": "String",
        "event_src.ip": "IPAddress",
        "event_src.hostname": "String",
        "numfield1": "Number",
        "datafield1": "String",
        "custom.kv": "KeyValue",
    }
    fields = [
        TaxonomyField(
            name=name,
            field_type=field_type,
            required=True,
            automatic=False,
            description=f"Minimal MP 28.0 test required field {name}",
        )
        for name, field_type in required.items()
    ]
    fields.extend(
        TaxonomyField(
            name=name,
            field_type=field_type,
            required=False,
            automatic=False,
            description=f"Minimal MP 28.0 test optional field {name}",
        )
        for name, field_type in optional.items()
    )
    fields.extend([
        TaxonomyField(
            name="event_src.host",
            field_type="String",
            required=False,
            automatic=True,
            description="Minimal MP 28.0 automatic event-source host field",
        ),
        TaxonomyField(
            name="uuid",
            field_type="UUID",
            required=False,
            automatic=True,
            description="Minimal MP 28.0 automatic event UUID field",
        ),
    ])
    values = [
        TaxonomyValue(field="action", value="remove", description="Remove action"),
        TaxonomyValue(field="object", value="resource", description="Resource object"),
        TaxonomyValue(field="status", value="success", description="Successful result"),
        TaxonomyValue(field="subject", value="account", description="Account subject"),
        TaxonomyValue(field="importance", value="info", description="Informational importance"),
        TaxonomyValue(field="event_src.category", value="Backup server", description="Backup server source"),
    ]
    return TaxonomySnapshot(
        taxonomy="mp_siem_28.0",
        fields=fields,
        values=values,
        categories=[],
    ).identified()
