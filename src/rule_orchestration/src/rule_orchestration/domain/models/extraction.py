"""Closed, target-neutral extraction contracts for coordinated rules."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from parser_agent.domain.models.primitives import RegistryModel


CapturePath = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$"),
]
"""A flattened dotted capture name such as ``kv.user`` or ``envelope.source``."""


class CaptureDefinition(RegistryModel):
    """Document one flattened value emitted by the extraction graph."""

    path: CapturePath = Field(description="Flattened capture reference used by semantic operations")
    description: str = Field(min_length=1, description="Operational meaning of the captured value")
    value_type: Literal["string"] = Field(default="string", description="Raw type before semantic conversion")
    required: bool = Field(description="Whether a matching observation must contain a nonempty value")


class EnvelopeAlternative(RegistryModel):
    """One allowed source representation in a probe envelope."""

    format: Literal["ipv4", "ipv6", "hostname"] = Field(description="Closed source-token grammar for this alternative")
    capture: CapturePath = Field(description="Flattened capture populated when this alternative matches")


class ProbeEnvelopeExtraction(RegistryModel):
    """Probe a source envelope and leave a typed body for the next extraction stage."""

    kind: Literal["probe_envelope"] = Field(default="probe_envelope", description="Discriminator for probe extraction")
    alternatives: list[EnvelopeAlternative] = Field(min_length=1, description="Mutually exclusive source alternatives")
    terminator: str = Field(min_length=1, description="Literal separating the envelope from the remaining body")
    remainder: Literal["cef"] = Field(description="Closed type of the unconsumed remainder")

    @model_validator(mode="after")
    def check_alternatives(self) -> "ProbeEnvelopeExtraction":
        formats = [item.format for item in self.alternatives]
        if len(formats) != len(set(formats)):
            raise ValueError("duplicate_envelope_format")
        return self


class KeyValueExtension(RegistryModel):
    """Describe the only key-value extension shape currently required by RuBackup."""

    kind: Literal["keyvalue"] = Field(default="keyvalue", description="Discriminator for key-value extension parsing")
    pair_separator: Literal[" "] = Field(default=" ", description="Single-space separator between key-value pairs")
    key_value_separator: Literal["="] = Field(default="=", description="Equals sign between each key and value")
    quote: Literal[""] = Field(default="", description="Empty quote marker required by the documented RuBackup formula")


class CefExtraction(RegistryModel):
    """Describe a CEF body without embedding Native or MP implementation objects."""

    kind: Literal["cef"] = Field(default="cef", description="Discriminator for CEF body extraction")
    cef_version: Literal[0] = Field(default=0, description="Numeric CEF envelope version")
    device_vendor: str = Field(min_length=1, description="Required constant CEF device vendor")
    device_product: str = Field(min_length=1, description="Required constant CEF device product")
    signature_id: str = Field(min_length=1, description="Required message identifier used for applicability")
    name: str = Field(min_length=1, description="Required human-readable event name used for applicability")
    extension: KeyValueExtension = Field(description="Extension parser following the CEF header")


class CaptureApplicability(RegistryModel):
    """Require an exact flattened capture value for the extraction graph to apply."""

    capture: CapturePath = Field(description="Capture whose value controls applicability")
    equals: str = Field(min_length=1, description="Exact required capture value")


class ExtractionGraph(RegistryModel):
    """Complete probe-plus-CEF extraction contract and its flattened capture schema."""

    envelope: ProbeEnvelopeExtraction = Field(description="Probe stage producing a CEF remainder")
    body: CefExtraction = Field(description="CEF stage consuming the probe remainder")
    captures: list[CaptureDefinition] = Field(min_length=1, description="Closed flattened capture schema")
    applicability: list[CaptureApplicability] = Field(
        default_factory=list,
        description="Exact capture constraints that distinguish this rule from other formats",
    )

    @model_validator(mode="after")
    def check_graph(self) -> "ExtractionGraph":
        paths = [item.path for item in self.captures]
        if len(paths) != len(set(paths)):
            raise ValueError("duplicate_capture_path")
        known = set(paths)
        for alternative in self.envelope.alternatives:
            if alternative.capture not in known:
                raise ValueError(f"unknown_capture_reference:{alternative.capture}")
        for condition in self.applicability:
            if condition.capture not in known:
                raise ValueError(f"unknown_capture_reference:{condition.capture}")
        return self

    def identified(self) -> "ExtractionGraph":
        """Return a copy whose unordered extraction collections have canonical ordering."""
        envelope = self.envelope.model_copy(update={
            "alternatives": sorted(self.envelope.alternatives, key=lambda item: item.format),
        })
        return self.model_copy(update={
            "envelope": envelope,
            "captures": sorted(self.captures, key=lambda item: item.path),
            "applicability": sorted(self.applicability, key=lambda item: (item.capture, item.equals)),
        })

    def capture(self, path: str) -> CaptureDefinition:
        """Return one declared capture or raise a stable contract error."""
        for item in self.captures:
            if item.path == path:
                return item
        raise ValueError(f"unknown_capture_reference:{path}")
