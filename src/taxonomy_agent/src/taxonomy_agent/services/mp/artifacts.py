"""Officially validate, persist, read back and package downloadable MP SIEM XP artifacts."""

from datetime import datetime, timezone
import hashlib
import io
import json
import zipfile

from mp_siem_sdk import MpEvidenceCase, config_from_env, get_mp_siem_sdk
from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.mapping import TaxonomyObservation
from taxonomy_agent.domain.models.mp_artifact import MpXpArtifact
from taxonomy_agent.services.reference import load_taxonomy
from taxonomy_agent.storage import mp_artifacts as artifact_repository
from taxonomy_agent.storage.db import Session as DbSession
from taxonomy_agent.storage.db import engine, ensure_schema, session_scope, utcnow


def _mp_utc_milliseconds(value: object) -> object:
    """Match official MP DateTime JSON formatting without changing the represented instant."""
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    elif isinstance(value, datetime):
        parsed = value
    else:
        return value
    if parsed.utcoffset() is None:
        return value
    utc = parsed.astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%S") + f".{utc.microsecond // 1000:03d}Z"


def _canonical_expected_event(
    taxonomy: str,
    expected_event: dict,
    *,
    parser_observation: dict | None = None,
) -> dict:
    datetime_fields = {
        field.name
        for field in load_taxonomy(taxonomy).fields
        if field.field_type == "DateTime"
    }
    merged = {
        key: _mp_utc_milliseconds(value) if key in datetime_fields else value
        for key, value in expected_event.items()
    }
    for key, value in (parser_observation or {}).items():
        canonical = _mp_utc_milliseconds(value) if key in datetime_fields else value
        if key in merged and merged[key] != canonical:
            raise ValueError(f"taxonomy_mp_parser_owned_output_conflict:{key}")
        merged[key] = canonical
    return merged


def prepare_mp_artifact(
    observation: TaxonomyObservation,
    *,
    negative_evidence: list[str],
    case_id: str,
    research_id: int,
    runtime_run_id: str | None,
    taxonomy: str,
    formula: str,
    expected_event: dict,
    parser_observation: dict | None = None,
) -> dict:
    """Independently compile/replay the submitted formula and retain exact successful bytes."""
    try:
        canonical_expected = _canonical_expected_event(
            taxonomy,
            expected_event,
            parser_observation=parser_observation,
        )
    except ValueError as error:
        return {
            "ok": False,
            "error": "taxonomy_mp_validation_failed",
            "errors": [str(error)],
        }
    evidence = [MpEvidenceCase(
        case_id=f"taxonomy_{research_id}_positive",
        raw=observation.raw_evidence,
        expect="normalized",
        expected_event=canonical_expected,
    )]
    evidence.extend(
        MpEvidenceCase(
            case_id=f"taxonomy_{research_id}_negative_{index}",
            raw=raw,
            expect="rejected",
        )
        for index, raw in enumerate(negative_evidence, start=1)
    )
    try:
        config = config_from_env()
        sdk = get_mp_siem_sdk()
        report = sdk.validate(formula, evidence, config)
        if not report.ok or not report.graph_ok or not report.replay_ok:
            return {
                "ok": False,
                "error": "taxonomy_mp_validation_failed",
                "validation": report.model_dump(mode="json"),
            }
        compiled = sdk.compile_formula(formula, config)
        if not compiled.ok or compiled.artifact is None:
            return {
                "ok": False,
                "error": "taxonomy_mp_validation_failed",
                "validation": report.model_dump(mode="json"),
                "compile": compiled.model_dump(mode="json"),
            }
        graph = compiled.artifact
        if graph.formula_sha256 != report.formula_sha256 or graph.graph_sha256 != report.graph_sha256:
            return {"ok": False, "error": "taxonomy_mp_artifact_mismatch"}
        artifact = MpXpArtifact(
            case_id=case_id,
            research_id=research_id,
            runtime_run_id=runtime_run_id,
            parser_id=observation.parser.parser_id,
            parser_release=observation.parser.parser_release,
            normalization_release=observation.parser.normalization_release,
            taxonomy_release=0,
            taxonomy=taxonomy,
            formula=formula.encode("utf-8"),
            graph=graph.graph_bytes,
            validation=report.model_dump(mode="json"),
        )
        return {"ok": True, "artifact": artifact, "validation": artifact.validation}
    except Exception as error:
        return {"ok": False, "error": "taxonomy_mp_validation_failed", "exception_type": type(error).__name__}


def store_mp_artifact(session: Session, artifact: MpXpArtifact, *, taxonomy_release: int) -> dict:
    """Insert exact XP bytes in the caller's publication transaction and return public metadata."""
    identified = artifact.identified(taxonomy_release=taxonomy_release, created_at=utcnow())
    stored = artifact_repository.put_artifact(session, identified)
    return stored.public_dict()


def store_unchanged_mp_artifact(artifact: MpXpArtifact, *, taxonomy_release: int) -> dict:
    """Persist an artifact for an already active mapping without creating a redundant release."""
    with session_scope() as session:
        return store_mp_artifact(session, artifact, taxonomy_release=taxonomy_release)


def get_mp_artifact(artifact_id: str) -> MpXpArtifact | None:
    ensure_schema()
    with DbSession(engine()) as session:
        return artifact_repository.get_artifact(session, artifact_id)


def get_mp_artifact_for_release(parser_id: str, taxonomy_release: int) -> MpXpArtifact | None:
    """Read the active artifact reused when mapping content is unchanged."""
    ensure_schema()
    with DbSession(engine()) as session:
        return artifact_repository.get_artifact_for_release(session, parser_id, taxonomy_release)


def list_mp_artifacts(*, runtime_run_id: str | None = None, parser_id: str | None = None, limit: int = 50) -> list[dict]:
    ensure_schema()
    with DbSession(engine()) as session:
        items = artifact_repository.list_artifacts(
            session,
            runtime_run_id=runtime_run_id,
            parser_id=parser_id,
            limit=limit,
        )
        return [item.public_dict() for item in items]


def list_latest_mp_formulas() -> list[dict]:
    """Return the complete latest-per-parser formula source for independent target exporters."""
    ensure_schema()
    with DbSession(engine()) as session:
        items = artifact_repository.list_latest_artifacts(session)
        return [
            {
                "artifact_id": item.artifact_id,
                "parser_id": item.parser_id,
                "taxonomy_release": item.taxonomy_release,
                "taxonomy": item.taxonomy,
                "formula_sha256": item.formula_sha256,
                "formula": item.formula.decode("utf-8"),
            }
            for item in items
        ]


def artifact_manifest(artifact: MpXpArtifact) -> dict:
    """Describe the exact downloadable package without host paths or SDK credentials."""
    manifest = artifact.public_dict()
    manifest.pop("validation", None)
    manifest["files"] = {
        "formula.xp": {"sha256": artifact.formula_sha256, "bytes": len(artifact.formula)},
        "formulas_graph.json": {"sha256": artifact.graph_sha256, "bytes": len(artifact.graph)},
        "validation.json": {"sha256": hashlib.sha256(_json_bytes(artifact.validation)).hexdigest()},
    }
    manifest["external_acceptance"] = artifact.validation.get("external_acceptance", "not_run")
    return manifest


def _json_bytes(payload: dict) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def artifact_package(artifact: MpXpArtifact) -> bytes:
    """Build a deterministic ZIP containing formula, graph, validation and release manifest."""
    entries = {
        "formula.xp": artifact.formula,
        "formulas_graph.json": artifact.graph,
        "manifest.json": _json_bytes(artifact_manifest(artifact)),
        "validation.json": _json_bytes(artifact.validation),
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as package:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            package.writestr(info, entries[name])
    return output.getvalue()
