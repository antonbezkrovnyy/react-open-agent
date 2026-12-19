"""Package-local coordinated transformation payload with canonical operation JSON shape."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from parser_agent.domain.models.primitives import NAME, RegistryModel


CapturePath = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$"),
]
"""Flattened dotted capture path such as ``kv.user`` or ``envelope.source``."""

ValueName = Annotated[str, StringConstraints(pattern=NAME.pattern)]
"""Snake-case logical value produced by a coordinated operation."""


class CaptureReference(RegistryModel):
    """Read one flattened capture as a coordinated operation input."""

    kind: Literal["capture"] = Field(default="capture", description="Discriminator for capture inputs")
    path: CapturePath = Field(description="Declared flattened capture path")


class ValueReference(RegistryModel):
    """Read the output of another coordinated operation."""

    kind: Literal["value"] = Field(default="value", description="Discriminator for logical-value inputs")
    name: ValueName = Field(description="Name of a declared coordinated operation output")


OperationInput = Annotated[CaptureReference | ValueReference, Field(discriminator="kind")]
"""Closed operation-input union matching the coordinated operations JSON shape."""


class CoordinatedOperationBase(RegistryModel):
    """Common output identity and missing-input policy for a coordinated operation."""

    output: ValueName = Field(description="Unique logical value produced by this operation")
    source: OperationInput = Field(description="Single typed capture or logical-value input")
    required: bool = Field(description="Missing input is an error when true; optional output is absent otherwise")

    @model_validator(mode="after")
    def check_capture_namespace(self):
        if isinstance(self.source, CaptureReference):
            namespace, _, name = self.source.path.partition(".")
            header_names = {"cef_version", "device_vendor", "device_product", "device_version", "signature_id", "name", "severity"}
            if namespace == "cef" and name not in header_names:
                raise ValueError(f"coordinated_capture_namespace_forbidden:{self.source.path}")
        return self


class StringConversion(CoordinatedOperationBase):
    """Preserve a string capture or value with explicit optional/required behavior."""

    kind: Literal["string"] = Field(default="string", description="Discriminator for string identity conversion")
    output_type: Literal["string"] = Field(default="string", description="Typed string output")


class SplitAndIndex(CoordinatedOperationBase):
    """Split on slash and select exactly the first element."""

    kind: Literal["split_and_index"] = Field(default="split_and_index", description="Discriminator for split/index")
    output_type: Literal["string"] = Field(default="string", description="Selected string element")
    delimiter: Literal["/"] = Field(default="/", description="Only slash is supported")
    index: Literal[0] = Field(default=0, description="Only the first element is supported")
    empty_part: Literal["error"] = Field(default="error", description="Empty selected elements are rejected")


class IpConversion(CoordinatedOperationBase):
    """Parse a string as an IPv4 or IPv6 address without silent repair."""

    kind: Literal["ip"] = Field(default="ip", description="Discriminator for IP parsing")
    output_type: Literal["ip"] = Field(default="ip", description="Typed IP output")
    invalid: Literal["error"] = Field(default="error", description="Invalid IP text is rejected")


class IsoDateTimeConversion(CoordinatedOperationBase):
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


CoordinatedOperation = Annotated[
    StringConversion | SplitAndIndex | IpConversion | IsoDateTimeConversion,
    Field(discriminator="kind"),
]
"""Closed coordinated operation union; arbitrary expressions and argument dictionaries are absent."""

CoordinatedTransformationPayload = Annotated[list[CoordinatedOperation], Field(min_length=1)]
"""Nonempty ordered coordinated operations carried by a case in canonical JSON shape."""
