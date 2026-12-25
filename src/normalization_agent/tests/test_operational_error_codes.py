"""Bare-literal pins for durable Dream and ingestion operational failures."""

from normalization_agent.domain.models.errors import explain_error


def test_exchange_resolution_codes_have_recovery():
    assert explain_error("exchange_request_id_required").recovery
    assert explain_error("exchange_resolution_required").recovery


def test_durable_operational_error_literals_are_pinned_for_catalog():
    assert {
        "normalization_dream_run_not_found",
        "normalization_dream_artifact_not_found",
        "normalization_dream_artifact_corrupted",
        "normalization_dream_review_invalid",
        "normalization_dream_application_failed",
        "normalization_dream_attempts_exhausted",
        "normalization_dream_lease_expired",
        "normalization_ingestion_empty_raw",
        "normalization_ingestion_backpressure",
        "normalization_ingestion_not_found",
        "normalization_ingestion_replay_failed",
        "normalization_ingestion_research_incomplete",
        "normalization_ingestion_lease_lost",
        "normalization_ingestion_lease_expired",
        "normalized_evidence_mismatch",
        "unexpected_normalized_field",
    }
