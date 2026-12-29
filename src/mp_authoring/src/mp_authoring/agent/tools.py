"""The unified toolset: thin deterministic wrappers over the three stage sessions.

No business logic here beyond stage sequencing; every verdict comes from the
wrapped engines (SDK, normalization session, taxonomy session/workbench).
"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import tool

from mp_authoring.agent.session import MpAuthoringSession, StageError


def build_tools(session: MpAuthoringSession) -> list:
    """Bind the toolset to one authoring session."""

    @tool
    def search_mp_reference(query: str, limit: int = 8) -> str:
        """Searches official MP SIEM docs (TEXT tokens, operators, transport fields, functions).

        Args:
            query: exact terms to search for.
            limit: max results.
        """
        from mp_siem_sdk import get_reference_search

        from parser_agent.services.semantic import embedding_client, model_name

        result = get_reference_search(embedding_client=embedding_client(), embedding_model=model_name()).search(query, limit=limit)
        return json.dumps(result, ensure_ascii=False)

    @tool
    def get_mp_reference_page(page: str, offset: int = 0, limit_chars: int = 6000) -> str:
        """Reads one official reference page with pagination.

        Args:
            page: page id from search_mp_reference results.
            offset: character offset inside the page.
            limit_chars: max characters to return.
        """
        from mp_siem_sdk import get_reference_search

        return json.dumps(get_reference_search().get_page(page, offset=offset, limit_chars=limit_chars), ensure_ascii=False)

    @tool
    def inspect_chain() -> str:
        """Shows the current chain state: dispatch status, parser case, releases of all three registries."""
        state = {
            "raw": session.raw[:400],
            "dispatch": session.dispatch,
            "parser_case_id": session.parser_case_id,
            "parser_id": session.parser_id,
            "formula_sha256": session.formula_sha256,
            "normalization_started": session.normalization_session is not None,
            "normalization_published": session.normalization_published,
            "taxonomy_started": session.taxonomy_session is not None,
            "published": session.published,
            "parser_release": session.runtime.parser_snapshot.version,
            "normalization_release": session.runtime.normalization_snapshot.version,
        }
        return json.dumps(state, ensure_ascii=False, default=str)

    @tool
    def search_formula_cases(parser_id: str = "", family: str = "", limit: int = 3) -> str:
        """Finds bounded same-profile submitted parser formula candidates (untrusted authoring history).

        Args:
            parser_id: filter by parser id prefix.
            family: filter by family.
            limit: max cases.
        """
        result = session.runtime.parser_cases.search_mp_cases(parser_id=parser_id, family=family, limit=limit)
        return json.dumps(result, ensure_ascii=False, default=str)

    @tool
    def get_formula_case(case_id: str) -> str:
        """Reads one scoped parser formula candidate; every reuse still needs fresh official replay.

        Args:
            case_id: case id from search_formula_cases.
        """
        result = session.runtime.parser_cases.get_mp_case(case_id)
        return json.dumps(result, ensure_ascii=False, default=str)

    @tool
    def validate_formula(formula: str, evidence: list[dict]) -> str:
        """Compiles the XP formula with official rcc and replays evidence through normalizer-cli.

        Parser replay must produce ONLY msgid and time. Positive evidence items:
        {"case_id": "...", "raw": "..."}; negative: {"case_id": "...", "raw": "...", "expect": "rejected"}.
        After ok=true stop diagnostic probes and submit this exact formula.

        Args:
            formula: the full XP formula bytes (TEXT plus msgid and time assignments only).
            evidence: replay evidence cases.
        """
        return json.dumps(session.validate_formula(formula, evidence), ensure_ascii=False, default=str)

    @tool
    def submit_parser_formula(parser_id: str, family: str, log_description: str, reason: str, formula: str) -> str:
        """Submits the validated formula as the parser case (formal parser stage of the chain).

        The formula bytes must equal the last successful validate_formula candidate.
        Use a parser_id that generalizes an existing covered format via revision, not a new
        overlapping id (dotted vs dashed hostname is one format).

        Args:
            parser_id: new or revised parser id (vendor.product.message).
            family: parser family (vendor.product).
            log_description: what the format is, for downstream agents.
            reason: why this parser/formula, one sentence.
            formula: exact validated XP formula bytes.
        """
        result = session.submit_parser_formula(parser_id, family, log_description, reason, formula)
        if result.get("ok"):
            started = session.start_normalization_stage()
            result["normalization_stage"] = started
        return json.dumps(result, ensure_ascii=False, default=str)

    def _normalization_session():
        if session.normalization_session is None:
            raise StageError("mp_formula_validation_required")
        return session.normalization_session

    @tool
    def upsert_normalization_definitions(definitions: dict) -> str:
        """Adds or replaces normalization definitions (fields, lookups, transforms, components, profiles) in the candidate.

        Args:
            definitions: {"normalization_fields": [...], "lookups": [...], "transforms": [...], "normalization_components": [...]}.
        """
        return json.dumps(_normalization_session().upsert_definitions(definitions), ensure_ascii=False, default=str)

    @tool
    def upsert_normalization_profile(profile: dict) -> str:
        """Adds or replaces the normalization profile of the current parser in the candidate.

        The profile declares rules mapping parser captures to normalized fields and the
        canonical time rule; canonical time MUST be a normalized field of every profile.
        Single fields/lookups/transforms go through upsert_normalization_definitions.

        Args:
            profile: the NormalizationProfileEdit payload for the current parser.
        """
        return json.dumps(_normalization_session().upsert_profile(profile), ensure_ascii=False, default=str)

    @tool
    def preview_normalization() -> str:
        """Deterministically runs the candidate profile on the session raw: captures, normalized fields, errors, lineage."""
        return json.dumps(_normalization_session().preview(session.raw, None), ensure_ascii=False, default=str)

    @tool
    def validate_normalization(detail: str = "summary") -> str:
        """Runs the full normalization release gate on the candidate.

        Args:
            detail: "summary" or "full".
        """
        from normalization_agent.agent.tools import _validation_for_model

        return json.dumps(_validation_for_model(_normalization_session().validate(), detail), ensure_ascii=False, default=str)

    @tool
    def save_normalization_draft() -> str:
        """Saves the validated candidate as a normalization draft (version 0)."""
        return json.dumps(_normalization_session().save(True), ensure_ascii=False, default=str)

    @tool
    def publish_normalization_release(draft_id: str) -> str:
        """Publishes the normalization draft as a release and opens the taxonomy stage.

        Args:
            draft_id: draft id from save_normalization_draft.
        """
        result = _normalization_session().publish(draft_id, True)
        if result.get("ok"):
            session.normalization_published = result
            try:
                result["taxonomy_stage"] = session.start_taxonomy_stage()
            except StageError as error:
                result["taxonomy_stage"] = {"ok": False, "error": error.code, "details": error.details}
        return json.dumps(result, ensure_ascii=False, default=str)

    @tool
    def search_taxonomy_fields(query: str, limit: int = 12) -> str:
        """Searches MP SIEM taxonomy fields (name, type, required, enums, description) deterministically.

        Args:
            query: substring or space-separated terms matched against field names and descriptions.
            limit: max fields.
        """
        taxonomy = session.taxonomy_service.taxonomy
        terms = [term.lower() for term in query.split() if term]
        scored = []
        for field in taxonomy.fields:
            name = field.name.lower()
            description = (field.description or "").lower()
            score = sum(1 for term in terms if term in name) * 3 + sum(1 for term in terms if term in description)
            if score <= 0:
                continue
            payload: dict[str, Any] = {
                "name": field.name,
                "type": str(getattr(field, "type", "")),
                "required": bool(getattr(field, "required", False)),
            }
            enums = getattr(field, "enum_values", None) or getattr(field, "values", None)
            if enums:
                payload["enum_values"] = list(enums)[:20]
            if description:
                payload["description"] = description[:300]
            scored.append((score, payload))
        scored.sort(key=lambda item: (-item[0], item[1]["name"]))
        return json.dumps({"ok": True, "fields": [item[1] for item in scored[:limit]]}, ensure_ascii=False)

    @tool
    def upsert_mapping(mapping: dict) -> str:
        """Adds or replaces the mapping of the current parser in the taxonomy candidate.

        Mapping sources must be normalized fields or captures; every meaningful distinct
        value needs a target; constants only for parser-invariant facts.

        Args:
            mapping: the MappingEdit payload for the current parser.
        """
        if session.taxonomy_session is None:
            return json.dumps({"ok": False, "error": "normalization_release_not_published"}, ensure_ascii=False)
        return json.dumps(session.taxonomy_session.upsert_mapping(mapping), ensure_ascii=False, default=str)

    @tool
    def preview_event() -> str:
        """Deterministically builds the event from the candidate mapping and the normalized input."""
        if session.taxonomy_session is None:
            return json.dumps({"ok": False, "error": "normalization_release_not_published"}, ensure_ascii=False)
        return json.dumps(session.taxonomy_session.preview(), ensure_ascii=False, default=str)

    @tool
    def validate_mapping() -> str:
        """Runs the taxonomy validation on the candidate mapping."""
        if session.taxonomy_session is None:
            return json.dumps({"ok": False, "error": "normalization_release_not_published"}, ensure_ascii=False)
        return json.dumps(session.taxonomy_session.validate(), ensure_ascii=False, default=str)

    @tool
    def publish_chain() -> str:
        """Final gate: compiles and replays the composed formula against the expected event (official SDK),
        saves and publishes the taxonomy release with the retained MP artifact. Returns the published event."""
        return json.dumps(session.publish_chain(), ensure_ascii=False, default=str)

    return [
        search_mp_reference,
        get_mp_reference_page,
        inspect_chain,
        search_formula_cases,
        get_formula_case,
        validate_formula,
        submit_parser_formula,
        upsert_normalization_definitions,
        upsert_normalization_profile,
        preview_normalization,
        validate_normalization,
        save_normalization_draft,
        publish_normalization_release,
        search_taxonomy_fields,
        upsert_mapping,
        preview_event,
        validate_mapping,
        publish_chain,
    ]
