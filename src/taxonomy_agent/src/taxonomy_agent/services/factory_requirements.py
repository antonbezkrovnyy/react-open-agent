"""Factory discovery and research/replay strategies for the shared Semantic RequirementClient."""

from normalization_agent.domain.models.registry import NormalizationResult
from normalization_agent.domain.models.transformations import SemanticCapability, SemanticExample, TransformationContract

from taxonomy_agent.domain.models.factory import FactoryRecordMetadata
from taxonomy_agent.domain.models.requirements import SemanticRequirement
from taxonomy_agent.engine.mapping import same_value
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy


def _not_proven(errors: list[str]) -> dict:
    return {"ok": False, "error": "taxonomy_semantic_input_not_proven", "capabilities": [], "mapping_errors": errors}


def discover_semantic_input(
    factory: RuntimeNativeTaxonomy,
    normalization: NormalizationResult | dict,
    *,
    factory_record: FactoryRecordMetadata,
    parser_release: int,
    normalization_release: int,
) -> dict:
    """Recover missing module sources only from exact historical evidence for the same RAW."""
    normalized = NormalizationResult.model_validate(normalization)
    _, execution = factory.map_normalized_detailed(
        normalized,
        record_id=factory_record.record_id,
        tenant_id=factory_record.tenant_id,
        received_timestamp=factory_record.received_timestamp,
        raw_reference=factory_record.raw_reference,
        parser_release=parser_release,
        normalization_release=normalization_release,
    )
    missing = [error for error in execution.errors if error.startswith("factory_module_incomplete:")]
    if execution.ok or not missing or len(missing) != len(execution.errors):
        return _not_proven(execution.errors)
    active = factory.load_active()
    if active is None:
        return _not_proven(execution.errors)

    capabilities: list[SemanticCapability] = []
    seen_targets: set[tuple[str, str]] = set()
    for error in missing:
        _, module_name, target = error.split(":", 2)
        module = next((item for item in active.modules if item.name == module_name), None)
        rule = None if module is None else next((item for item in module.mappings if item.target == target), None)
        if (
            module is None
            or rule is None
            or rule.source_kind != "normalized_field"
            or rule.source is None
            or rule.source in normalized.normalized
            or (module_name, target) in seen_targets
        ):
            return _not_proven(execution.errors)
        source = rule.source
        candidates = [
            observed
            for case in module.positive_evidence
            if case.input.raw_evidence == normalized.raw
            for observed in case.input.normalized
            if observed.name == source
        ]
        if not candidates:
            return _not_proven(execution.errors)
        first = candidates[0]
        if any(not same_value(item.value, first.value) or item.type != first.type for item in candidates[1:]):
            return _not_proven(execution.errors)
        source_captures = {
            pointer
            for item in candidates
            for pointer in item.lineage.source_values
        }
        source_capture = next(iter(source_captures)) if len(source_captures) == 1 else None
        source_value = None
        if source_capture is not None:
            source_value = first.lineage.source_values[source_capture]
            if any(
                not same_value(item.lineage.source_values.get(source_capture), source_value)
                for item in candidates[1:]
            ):
                return _not_proven(execution.errors)
        capabilities.append(SemanticCapability(
            semantic_capability=f"{module_name}.{target}",
            expected_contract=TransformationContract(
                type=first.type,
                source_capture=source_capture,
            ),
            evidence=[SemanticExample(
                raw=normalized.raw,
                value=first.value,
                source_value=source_value,
                context=normalized.context,
            )],
        ))
        seen_targets.add((module_name, target))
    if not capabilities:
        return _not_proven(execution.errors)
    return {
        "ok": True,
        "capabilities": [item.model_dump(mode="json") for item in capabilities],
        "taxonomy_release": active.version,
    }


def research_requirement(
    factory: RuntimeNativeTaxonomy,
    current: SemanticRequirement,
    *,
    runner,
    trajectory=None,
) -> dict:
    """Run Factory research after the shared upstream chain closes, using actual current releases."""
    if current.factory_record is None:
        return {"ok": False, "error": "factory_record_metadata_required"}
    actual_releases = {
        "parser_release": factory.normalization_service.parser_snapshot.version,
        "normalization_release": factory.normalization_service.snapshot.version,
    }
    expected_releases = {
        "parser_release": current.parser_release,
        "normalization_release": current.normalization_release,
    }
    if expected_releases != actual_releases:
        return {
            "ok": False,
            "error": "requirement_release_mismatch",
            "expected": expected_releases,
            "actual": actual_releases,
        }
    first = current.evidence[0]
    first_context = first.context.model_dump(mode="json") if first.context is not None else {}
    normalized = NormalizationResult.model_validate(
        factory.normalization_service.normalize(current.parser_id, first.raw, first_context),
    )
    result = runner(
        normalized,
        record_id=current.factory_record.record_id,
        tenant_id=current.factory_record.tenant_id,
        received_timestamp=current.factory_record.received_timestamp,
        raw_reference=current.factory_record.raw_reference,
        parser_release=current.parser_release,
        normalization_release=current.normalization_release,
        task=(
            "Resolve this shared semantic requirement through the existing Factory research and release gates: "
            f"{current.requirement_id}; capabilities={','.join(item.semantic_capability for item in current.capabilities)}; "
            f"parser_release={current.parser_release}; normalization_release={current.normalization_release}; "
            f"normalization_field={current.normalization_field or 'see current observation'}. "
            "Inspect actual normalized values and lineage; never copy varying values into constants."
        ),
        runtime_run_id=current.runtime_run_id,
        trajectory=trajectory,
    )
    if not result.get("ok"):
        return result
    active = factory.load_active()
    if active is None:
        return {"ok": False, "error": "factory_active_release_missing"}
    return {
        "ok": True,
        "taxonomy_release": active.version,
        "case_id": (result.get("case") or {}).get("case_id"),
        "research_id": result.get("research_id"),
        "draft_id": (result.get("draft") or {}).get("draft_id"),
        "publish": result.get("publish"),
        "research": result,
    }


def replay_requirement(current: SemanticRequirement, taxonomy_release: int, factory: RuntimeNativeTaxonomy) -> dict:
    """Close only when every requested value is present and consumed by exact Factory lineage."""
    if current.factory_record is None:
        return {"ok": False, "error": "factory_record_metadata_required"}
    if current.normalization_field is None:
        return {"ok": False, "error": "requirement_readback_required"}
    active = factory.load_active()
    if active is None or active.version != taxonomy_release:
        return {"ok": False, "error": "requirement_release_mismatch"}
    upstream_fields = {
        item["capability"]: item["field"]
        for item in current.checkpoint.get("upstream_readback", {}).get("capabilities", [])
        if isinstance(item.get("capability"), str) and isinstance(item.get("field"), str)
    }
    cases = []
    for capability in current.capabilities:
        field = (
            current.checkpoint.get("capabilities", {}).get(capability.semantic_capability, {}).get("field")
            or upstream_fields.get(capability.semantic_capability)
            or current.normalization_field
        )
        for example in capability.evidence:
            normalized = NormalizationResult.model_validate(
                factory.normalization_service.normalize(
                    current.parser_id,
                    example.raw,
                    example.context.model_dump(mode="json") if example.context is not None else {},
                ),
            )
            actual_value = normalized.normalized.get(field)
            if not same_value(actual_value, example.value):
                return {
                    "ok": False,
                    "error": "requirement_replay_failed",
                    "capability": capability.semantic_capability,
                    "expected": example.value,
                    "actual": actual_value,
                }
            record = factory.build_input(
                normalized,
                record_id=current.factory_record.record_id,
                tenant_id=current.factory_record.tenant_id,
                received_timestamp=current.factory_record.received_timestamp,
                raw_reference=current.factory_record.raw_reference,
                parser_release=current.parser_release,
                normalization_release=current.normalization_release,
            )
            execution = factory.map(record)
            consumed = any(
                item.normalized_field == field and same_value(item.source_value, example.value)
                for item in execution.result.lineage
            )
            if (
                not execution.ok
                or execution.result.releases.factory_release != taxonomy_release
                or not consumed
            ):
                return {
                    "ok": False,
                    "error": "requirement_replay_failed",
                    "capability": capability.semantic_capability,
                    "field": field,
                    "mapping_errors": execution.errors,
                }
            cases.append({
                "capability": capability.semantic_capability,
                "field": field,
                "result": execution.result.model_dump(mode="json"),
            })
    return {"ok": True, "readback": {"taxonomy_release": taxonomy_release, "cases": cases}}
