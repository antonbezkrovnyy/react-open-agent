"""Package-local coordinated extraction payload.

The JSON shape mirrors the neutral probe-envelope + CEF contract used by coordinated
RuleSpec assembly, without importing that package or exposing Native component names,
MP TEXT, or an arbitrary grammar to the model.
"""
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from .primitives import RegistryModel


CoordinatedCapturePath = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$"),
]
"""Flattened dotted capture reference such as ``envelope.source`` or ``kv.user``."""


class CoordinatedCapture(RegistryModel):
    """One flattened capture declared by a coordinated extraction payload."""

    path: CoordinatedCapturePath = Field(description="Flattened capture reference used by coordinated assembly")
    description: str = Field(min_length=1, description="Operational meaning of the captured value")
    value_type: Literal["string"] = Field(default="string", description="Raw type before downstream semantic conversion")
    required: bool = Field(description="Whether a matching observation must contain a nonempty value")


class CoordinatedEnvelopeAlternative(RegistryModel):
    """One source representation accepted by the coordinated probe envelope."""

    format: Literal["ipv4", "ipv6", "hostname"] = Field(description="Closed source-token format")
    capture: CoordinatedCapturePath = Field(description="Declared flattened capture populated by this alternative")


class CoordinatedProbeEnvelope(RegistryModel):
    """Probe source alternatives and preserve a CEF remainder."""

    kind: Literal["probe_envelope"] = Field(default="probe_envelope", description="Probe-envelope discriminator")
    alternatives: list[CoordinatedEnvelopeAlternative] = Field(
        min_length=1,
        description="Mutually exclusive source alternatives",
    )
    terminator: str = Field(min_length=1, description="Literal separator between the source envelope and CEF body")
    remainder: Literal["cef"] = Field(description="Closed remainder type consumed by the next stage")

    @model_validator(mode="after")
    def check_alternatives(self):
        formats = [item.format for item in self.alternatives]
        if len(formats) != len(set(formats)):
            raise ValueError("duplicate_coordinated_envelope_format")
        return self


class CoordinatedKeyValueExtension(RegistryModel):
    """Closed key-value extension shape required by coordinated CEF extraction."""

    kind: Literal["keyvalue"] = Field(default="keyvalue", description="Key-value extension discriminator")
    pair_separator: Literal[" "] = Field(default=" ", description="Single-space separator between pairs")
    key_value_separator: Literal["="] = Field(default="=", description="Equals sign between key and value")
    quote: Literal[""] = Field(default="", description="Empty quote marker from the coordinated extraction contract")


class CoordinatedCefExtraction(RegistryModel):
    """Closed CEF body description with no Native or MP implementation objects."""

    kind: Literal["cef"] = Field(default="cef", description="CEF extraction discriminator")
    cef_version: Literal[0] = Field(default=0, description="Numeric CEF envelope version")
    device_vendor: str = Field(min_length=1, description="Required CEF device vendor")
    device_product: str = Field(min_length=1, description="Required CEF device product")
    signature_id: str = Field(min_length=1, description="Required message identifier used for applicability")
    name: str = Field(min_length=1, description="Required CEF event name used for applicability")
    extension: CoordinatedKeyValueExtension = Field(
        default_factory=CoordinatedKeyValueExtension,
        description="Key-value parser following the CEF header",
    )


class CoordinatedApplicability(RegistryModel):
    """Exact flattened capture constraint distinguishing the coordinated rule."""

    capture: CoordinatedCapturePath = Field(description="Declared capture whose value controls applicability")
    equals: str = Field(min_length=1, description="Exact required capture value")


class CoordinatedExtractionPayload(RegistryModel):
    """Closed probe-envelope + CEF payload supplied through ``set_case``."""

    envelope: CoordinatedProbeEnvelope = Field(description="Probe stage producing the CEF remainder")
    body: CoordinatedCefExtraction = Field(description="CEF stage consuming the probe remainder")
    captures: list[CoordinatedCapture] = Field(min_length=1, description="Closed flattened capture schema")
    applicability: list[CoordinatedApplicability] = Field(
        default_factory=list,
        description="Exact capture constraints required for this coordinated rule",
    )

    @model_validator(mode="after")
    def check_payload(self):
        paths = [item.path for item in self.captures]
        if len(paths) != len(set(paths)):
            raise ValueError("duplicate_coordinated_capture")
        known = set(paths)
        header_names = {"cef_version", "device_vendor", "device_product", "device_version", "signature_id", "name", "severity"}
        for path in paths:
            namespace, _, name = path.partition(".")
            if namespace == "cef" and name not in header_names:
                raise ValueError(f"coordinated_capture_namespace_forbidden:{path}")
        for alternative in self.envelope.alternatives:
            if alternative.capture not in known:
                raise ValueError(f"unknown_coordinated_capture:{alternative.capture}")
        for condition in self.applicability:
            if condition.capture not in known:
                raise ValueError(f"unknown_coordinated_capture:{condition.capture}")
        return self

    def capture(self, path: str) -> CoordinatedCapture:
        """Return one declared capture or raise a stable scope-contract error."""
        for item in self.captures:
            if item.path == path:
                return item
        raise ValueError(f"unknown_coordinated_capture:{path}")
