"""Closed MP SIEM 28.0 syntax AST used by deterministic rule generation."""

from typing import Annotated, Literal

from pydantic import Field

from parser_agent.domain.models.primitives import RegistryModel


_FIELD_NAME = r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*$"
_HASH = r"^[0-9a-f]{64}$"
_XP_STRING = r"^[^\"'\\\x00-\x1f]*$"
_TEXT_LITERAL = r"^[^{}'\\\x00-\x1f]+$"


class MpVariableRef(RegistryModel):
    """Reference to an XP variable without its serialized dollar prefix."""

    kind: Literal["variable"] = Field(description="Discriminator for an XP variable reference")
    name: str = Field(pattern=_FIELD_NAME, description="ASCII variable name without the leading dollar sign")


class MpFieldRef(RegistryModel):
    """Reference to one flat MP SIEM normalized-event field."""

    kind: Literal["field"] = Field(description="Discriminator for a normalized-event field reference")
    name: str = Field(pattern=_FIELD_NAME, description="Flat event-field name with literal dot separators")


MpCaptureTarget = Annotated[MpVariableRef | MpFieldRef, Field(discriminator="kind")]


class MpSimpleToken(RegistryModel):
    """One argument-free TEXT token supported by the RuBackup extraction subset."""

    kind: Literal["IPV4", "IPV6", "HOSTNAME", "NUMBER"] = Field(
        description="Closed argument-free token name and its discriminator",
    )


class MpUntilToken(RegistryModel):
    """TEXT UNTIL token retaining its exact nonempty delimiter."""

    kind: Literal["UNTIL"] = Field(description="UNTIL token discriminator")
    delimiter: str = Field(
        min_length=1,
        pattern=_XP_STRING,
        description="Exact delimiter excluded from the captured value",
    )


class MpKeyValueToken(RegistryModel):
    """TEXT KEYVALUE token with explicit separators and optional value escape."""

    kind: Literal["KEYVALUE"] = Field(description="KEYVALUE token discriminator")
    pair_separator: str = Field(
        min_length=1,
        max_length=1,
        pattern=_XP_STRING,
        description="Character separating key-value pairs",
    )
    key_separator: str = Field(
        min_length=1,
        max_length=1,
        pattern=_XP_STRING,
        description="Character separating each key from its value",
    )
    value_escape: str = Field(
        max_length=1,
        pattern=_XP_STRING,
        description="Exact value escape character, or the explicitly empty string; never replaced by a default",
    )


MpToken = Annotated[MpSimpleToken | MpUntilToken | MpKeyValueToken, Field(discriminator="kind")]


class MpTextLiteral(RegistryModel):
    """Exact fixed text between TEXT template nodes."""

    kind: Literal["literal"] = Field(description="Fixed-text node discriminator")
    text: str = Field(
        min_length=1,
        pattern=_TEXT_LITERAL,
        description="Literal text whose whitespace and pipe characters are significant",
    )


class MpTextCapture(RegistryModel):
    """One token capture to a variable, direct event field, or anonymous discard."""

    kind: Literal["capture"] = Field(description="Token-capture node discriminator")
    target: MpCaptureTarget | None = Field(
        description="Capture destination, or null for the supported anonymous NUMBER discard",
    )
    token: MpToken = Field(description="Typed token that recognizes and produces the captured value")


class MpStaticCapture(RegistryModel):
    """Static string field producer embedded directly in a TEXT template."""

    kind: Literal["static_capture"] = Field(description="Static TEXT field-production node discriminator")
    target: MpFieldRef = Field(description="Flat event field receiving the static string")
    value: str = Field(
        pattern=_XP_STRING,
        description="Exact static string, such as the RuBackup message identifier 603",
    )


class MpTextChoice(RegistryModel):
    """Mutually exclusive direct-field token captures separated by top-level pipes."""

    kind: Literal["choice"] = Field(description="Capture-alternative node discriminator")
    options: tuple[MpTextCapture, ...] = Field(
        min_length=2,
        description="Ordered alternatives; repeated targets are legal only within this one choice",
    )


MpTextPart = Annotated[
    MpTextLiteral | MpTextCapture | MpStaticCapture | MpTextChoice,
    Field(discriminator="kind"),
]


class MpTextTemplate(RegistryModel):
    """Ordered lossless subset of an MP TEXT format string."""

    parts: tuple[MpTextPart, ...] = Field(
        min_length=1,
        description="Ordered literals, captures, static producers and choices",
    )


class MpStringLiteral(RegistryModel):
    """XP double-quoted string literal in the conservative supported character subset."""

    kind: Literal["string"] = Field(description="String-literal expression discriminator")
    value: str = Field(pattern=_XP_STRING, description="Exact string value without serialized quotes")


class MpKeyLookup(RegistryModel):
    """XP string-key lookup into a variable previously captured as KeyValue."""

    kind: Literal["key_lookup"] = Field(description="KeyValue string-key lookup discriminator")
    variable: MpVariableRef = Field(description="KeyValue variable being indexed")
    key: MpStringLiteral = Field(description="Exact string key used for the lookup")


class MpCsvIndex(RegistryModel):
    """XP csv call over a KeyValue lookup followed by the supported zero index."""

    kind: Literal["csv_index"] = Field(description="Indexed csv-call expression discriminator")
    source: MpKeyLookup = Field(description="Dynamic string source obtained from a KeyValue lookup")
    delimiter: MpStringLiteral = Field(description="Exact CSV element delimiter")
    escape: MpStringLiteral = Field(description="Exact CSV escape string, including an explicitly empty string")
    index: Literal[0] = Field(default=0, description="Zero-based first-element index; other indexes are unsupported")


MpExpression = Annotated[MpStringLiteral | MpKeyLookup | MpCsvIndex, Field(discriminator="kind")]


class MpAssignment(RegistryModel):
    """One normalized-event field assignment in the rule operator block."""

    target: MpFieldRef = Field(description="Flat event field assigned by this statement")
    expression: MpExpression = Field(description="Closed typed expression producing the field value")


class MpSiemRule(RegistryModel):
    """Complete syntax-only MP rule composed of TEXT and ordered assignments."""

    text: MpTextTemplate = Field(description="Typed TEXT extraction template")
    assignments: tuple[MpAssignment, ...] = Field(
        min_length=1,
        description="Ordered normalized-event assignments preserved by the renderer",
    )


class MpSiemRuleVariant(RegistryModel):
    """Syntax AST pinned independently to syntax, taxonomy and semantic-spec identities."""

    target: str = Field(min_length=1, description="Taxonomy target identifier, independently of syntax_version")
    syntax_version: Literal["28.0"] = Field(description="Official MP syntax reference version implemented by this AST")
    taxonomy_reference_hash: str = Field(
        pattern=_HASH,
        description="Content hash of the exact taxonomy snapshot used for field and Enum validation",
    )
    semantic_spec_hash: str = Field(pattern=_HASH, description="Content identity of the source Semantic RuleSpec")
    rule: MpSiemRule = Field(description="Round-trippable MP syntax rule")


class MpRuleParseResult(RegistryModel):
    """Total parser result with a rule only when no typed parse failure occurred."""

    ok: bool = Field(description="True exactly when parsing produced a rule and errors is empty")
    rule: MpSiemRule | None = Field(default=None, description="Parsed rule, or null after any parse failure")
    errors: list[str] = Field(default_factory=list, description="Stable catalogued syntax or unsupported-construct errors")
