"""Closed semantic value operations required by the RuBackup vertical slice."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from parser_agent.domain.models.primitives import NAME, RegistryModel
from rule_orchestration.domain.models.extraction import CapturePath


ValueName = Annotated[str, StringConstraints(pattern=NAME.pattern)]
"""Snake-case logical value name produced by a semantic operation."""


class CaptureReference(RegistryModel):
    """Read one flattened capture as an operation input."""

    kind: Literal["capture"] = Field(default="capture", description="Discriminator for capture inputs")
    path: CapturePath = Field(description="Declared flattened capture path")


class ValueReference(RegistryModel):
    """Read the output of another semantic operation."""

    kind: Literal["value"] = Field(default="value", description="Discriminator for logical-value inputs")
    name: ValueName = Field(description="Name of a declared semantic operation output")


OperationInput = Annotated[
    CaptureReference | ValueReference,
    Field(discriminator="kind"),
]
"""Closed operation-input union; arbitrary expressions are intentionally absent."""


class SemanticOperationBase(RegistryModel):
    """Common identity and missing-value policy for one typed semantic operation."""

    output: ValueName = Field(description="Unique logical value produced by this operation")
    source: OperationInput = Field(description="Single typed capture or logical-value input")
    required: bool = Field(description="Missing input is an error when true; optional output is absent otherwise")


class StringConversion(SemanticOperationBase):
    """Preserve a string capture or value with explicit optional/required behavior."""

    kind: Literal["string"] = Field(default="string", description="Discriminator for string identity conversion")
    output_type: Literal["string"] = Field(default="string", description="Typed string output")


class SplitAndIndex(SemanticOperationBase):
    """Split a string on a closed delimiter and select one exact element."""

    kind: Literal["split_and_index"] = Field(default="split_and_index", description="Discriminator for split/index")
    output_type: Literal["string"] = Field(default="string", description="Selected string element")
    delimiter: Literal["/"] = Field(default="/", description="Only delimiter supported by the RuBackup contract")
    index: Literal[0] = Field(default=0, description="Only the first element is supported")
    empty_part: Literal["error"] = Field(default="error", description="Empty selected elements are rejected")


class IpConversion(SemanticOperationBase):
    """Parse a string as an IPv4 or IPv6 address without silent repair."""

    kind: Literal["ip"] = Field(default="ip", description="Discriminator for IP parsing")
    output_type: Literal["ip"] = Field(default="ip", description="Typed IP output")
    invalid: Literal["error"] = Field(default="error", description="Invalid IP text is rejected")


class IsoDateTimeConversion(SemanticOperationBase):
    """Parse ISO datetime text with explicit offset and naive-timezone semantics."""

    kind: Literal["iso_datetime"] = Field(default="iso_datetime", description="Discriminator for ISO datetime parsing")
    output_type: Literal["timestamp"] = Field(default="timestamp", description="Timezone-aware ISO timestamp output")
    aware: Literal["preserve_offset"] = Field(
        default="preserve_offset",
        description="Offset-aware input retains its represented instant and offset",
    )
    naive: Literal["require_context_timezone"] = Field(
        default="require_context_timezone",
        description="Naive input requires EvidenceContext.timezone; current time is never substituted",
    )
    empty: Literal["error"] = Field(default="error", description="Empty or invalid datetime text is rejected")


SemanticOperation = Annotated[
    StringConversion | SplitAndIndex | IpConversion | IsoDateTimeConversion,
    Field(discriminator="kind"),
]
"""Closed semantic operation union; no arbitrary operation name or argument dictionary."""
