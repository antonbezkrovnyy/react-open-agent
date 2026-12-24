"""Factory research case-form and model-facing response contracts."""

from typing import Literal

from pydantic import Field

from parser_agent.domain.models.primitives import RegistryModel
from taxonomy_agent.domain.models.factory import (
    FactoryApplicability,
    FactoryCore,
    FactoryMappingRule,
    FactoryModuleField,
    NonBlank,
    ParserId,
    RegistryName,
)
from taxonomy_agent.domain.models.mapping import TaxonomyObservation


class FactoryModuleEdit(RegistryModel):
    """Compact model-facing module edit; the controller attaches exact observation evidence and content identity."""

    name: RegistryName = Field(description="Canonical module name to create or evolve")
    description: NonBlank = Field(description="Purpose and semantic applicability boundary of the module")
    aliases: list[RegistryName] = Field(default_factory=list, description="Alternative module names available for reuse")
    fields: list[FactoryModuleField] = Field(min_length=1, description="Typed field semantics and concrete consumers")
    applicability: FactoryApplicability = Field(description="Declarative conditions controlling module activation")
    mappings: list[FactoryMappingRule] = Field(min_length=1, description="Complete normalized/constant field mappings")
    expected_values: dict[str, object] = Field(
        description="Exact emitted values expected from the positive observation; timestamps use canonical UTC Z",
    )
    negative_reason: NonBlank = Field(description="Concrete boundary demonstrated by the controller-derived negative case")
    negative_input: TaxonomyObservation | None = Field(
        default=None,
        description="Typed non-null counterexample required only when every applicability condition uses present=false",
    )


class FactoryMappingEdit(RegistryModel):
    """Compact Core mapping edit for one scoped observation without a duplicated evidence envelope."""

    parser_id: ParserId = Field(description="Scoped parser identity copied from trusted observation metadata")
    normalization_release: int = Field(ge=0, description="Exact normalization release copied from observation metadata")
    mappings: list[FactoryMappingRule] = Field(
        default_factory=list,
        description="Executable rules for every expected non-metadata Core field; expected_core is only an assertion",
    )
    unused_normalized_reasons: dict[str, NonBlank] | None = Field(
        default=None,
        description="Concrete reasons for normalized fields intentionally not emitted into Core or modules",
    )
    expected_core: FactoryCore = Field(description="Complete expected Core for the controller-attached current record")
    expected_modules: dict[str, dict[str, object]] = Field(
        default_factory=dict,
        description="Exact expected values for every applied module in the current record",
    )


FactoryVerdict = Literal["reuse", "extend", "new_mapping", "blocked"]


class FactoryCaseResult(RegistryModel):
    """Code-derived submission identity; model output never assigns this verdict."""

    verdict: FactoryVerdict = Field(description="Code-derived reuse, evolution, new mapping or blocked outcome")
    parser_id: str = Field(description="Scoped parser identity")
    state_hash: str = Field(description="Exact validated Factory candidate content hash")
    reason: NonBlank = Field(description="Concrete semantic justification for the submitted outcome")
    limitations: list[NonBlank] = Field(default_factory=list, description="Known residual limitations")
    draft_id: str | None = Field(default=None, description="Controller-created draft identity when a new release is needed")


class FactoryCaseForm(RegistryModel):
    """Model-writable Factory case slots with code-owned submitted result."""

    reason: str | None = Field(default=None, description="Required semantic justification before submit")
    limitations: str | None = Field(default=None, description="Optional residual limitation; mandatory when blocked")
    submitted_result: FactoryCaseResult | None = Field(
        default=None,
        description="Code-owned accepted result attached only after validation and one-winner submit",
    )


class FactoryResponse(RegistryModel):
    """Final model response checked against the code-derived case submission."""

    decision: FactoryVerdict = Field(description="Decision that must equal the code-derived case verdict")
    parser_id: str = Field(description="Scoped parser identity; no other parser is accepted")
    reason: NonBlank = Field(description="Concrete semantic justification")
    state_hash: str = Field(description="Latest successful Factory validation content hash")
    limitations: list[NonBlank] = Field(default_factory=list, description="Residual limitations or empty list")
