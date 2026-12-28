"""Public deterministic taxonomy runtime for persistence, search and event mapping."""

from collections.abc import Callable
from threading import RLock
from typing import cast

from normalization_agent.domain.models.registry import NormalizationResult
from normalization_agent.domain.models.transformations import SemanticCapability, SemanticExample, TransformationContract
from normalization_agent.services.runtime import NormalizationRuntimeBase, runtime_class_for_mode
from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.mapping import MappingEvidenceCase, MappingResult
from taxonomy_agent.domain.mp.artifact import MpXpArtifact
from taxonomy_agent.domain.models.taxonomy import TaxonomyCategory, TaxonomyField, TaxonomySnapshot, TaxonomyValue
from taxonomy_agent.engine.mapping import apply_mapping
from taxonomy_agent.engine.observation import build_observation
from taxonomy_agent.services.mp.publication import publish_draft as publish_release
from taxonomy_agent.services.reference import SUPPORTED_TAXONOMIES, load_taxonomy, require_taxonomy_scope
from taxonomy_agent.services.search import GuidelineDetail, SearchDetail, SearchMode, SemanticMode, TaxonomySearchService
from taxonomy_agent.services.semantic import embedding_client as configured_embedding_client
from taxonomy_agent.services.semantic import (
    documents_state_hash,
    index_snapshot,
    model_name,
    semantic_mode as configured_semantic_mode,
)
from taxonomy_agent.storage import drafts, releases, semantic_index
from taxonomy_agent.storage.db import engine, ensure_schema, session_scope
from taxonomy_agent.storage.scope import require_registry_mode


class RuntimeMpTaxonomy:
    """Orchestrate the active release, drafts, persistent search and normalized mapping."""

    def __init__(
        self,
        normalization_service: NormalizationRuntimeBase | None = None,
        *,
        embedding_client: object | None = None,
        embedding_model: str | None = None,
        semantic_mode: SemanticMode | None = None,
        taxonomy: str,
    ) -> None:
        if taxonomy not in SUPPORTED_TAXONOMIES:
            raise ValueError(f"taxonomy_reference_scope_mismatch:expected={SUPPORTED_TAXONOMIES}:actual={taxonomy}")
        ensure_schema()
        with Session(engine()) as session:
            require_registry_mode(session, "mp")
        self.taxonomy = taxonomy
        self._taxonomy_seed = load_taxonomy(taxonomy)
        self.normalization_service = normalization_service or runtime_class_for_mode("mp")()
        self._embedding_client = embedding_client
        self._embedding_model = embedding_model or model_name()
        self._semantic_mode: SemanticMode = semantic_mode or cast(SemanticMode, configured_semantic_mode())
        self._search_services: dict[tuple[str, str], TaxonomySearchService] = {}
        self._search_services_lock = RLock()

    def _client(self):
        if self._semantic_mode == "lexical":
            return None
        return self._embedding_client if self._embedding_client is not None else configured_embedding_client()

    def _reference(self) -> TaxonomySnapshot:
        return self._taxonomy_seed.identified()

    @property
    def document_count(self) -> int:
        """Return the complete field+Enum+category document count for prompt and tool text."""
        return len(self._taxonomy_seed.fields) + len(self._taxonomy_seed.values) + len(self._taxonomy_seed.categories)

    def load_active(self) -> TaxonomySnapshot:
        """Load the active release only when it belongs to this service's selected reference."""
        ensure_schema()
        with Session(engine()) as session:
            require_registry_mode(session, "mp")
            return require_taxonomy_scope(releases.load_active(session, self._reference()), self.taxonomy)

    def load_release(self, version: int) -> TaxonomySnapshot | None:
        """Load a same-reference historical release, including its version-zero seed."""
        ensure_schema()
        with Session(engine()) as session:
            require_registry_mode(session, "mp")
            snapshot = releases.load_release(session, version, self._reference())
        return require_taxonomy_scope(snapshot, self.taxonomy) if snapshot is not None else None

    def status(self) -> dict:
        """Report active content and persistent semantic completeness for this model."""
        snapshot = self.load_active()
        with Session(engine()) as session:
            indexed = semantic_index.count_embeddings(session, self._embedding_model)
            state = semantic_index.index_state(session, self._embedding_model)
        return {
            "ok": True,
            "taxonomy": snapshot.taxonomy,
            "release": snapshot.version,
            "content_hash": snapshot.content_hash,
            "fields": len(snapshot.fields),
            "values": len(snapshot.values),
            "categories": len(snapshot.categories),
            "mappings": len(snapshot.mappings),
            "semantic_embeddings": indexed,
            "semantic_indexed": state == documents_state_hash(snapshot),
            "embedding_model": self._embedding_model,
        }

    def get_draft(self, draft_id: str) -> dict | None:
        """Read one full draft and its version-zero candidate snapshot."""
        ensure_schema()
        with Session(engine()) as session:
            require_registry_mode(session, "mp")
            return drafts.get_draft(session, draft_id)

    def drafts(self) -> dict:
        """List draft summaries without publishing or mutating them."""
        ensure_schema()
        with Session(engine()) as session:
            require_registry_mode(session, "mp")
            items = drafts.list_drafts(session)
        return {"ok": True, "items": items, "total": len(items)}

    def releases(self) -> dict:
        """List persistent releases plus the bundled version-zero baseline."""
        active = self.load_active()
        with Session(engine()) as session:
            records = releases.list_releases(session)
            items = [{
                "version": record.version,
                "content_hash": record.content_hash,
                "normalization_release": record.normalization_release,
                "created_at": record.created_at,
                "active": record.version == active.version,
            } for record in records if TaxonomySnapshot.model_validate(record.payload).taxonomy == self.taxonomy]
        seed = self._reference()
        items.append({
            "version": 0,
            "content_hash": seed.content_hash,
            "normalization_release": 0,
            "created_at": None,
            "active": active.version == 0,
        })
        return {"ok": True, "items": items, "total": len(items)}

    def save_draft(
        self,
        snapshot: TaxonomySnapshot,
        *,
        normalization_release: int | None = None,
        base_release: int | None = None,
    ) -> dict:
        """Save only version-zero content under its complete base/release identity."""
        if snapshot.version != 0:
            return {"ok": False, "error": "taxonomy_draft_version_must_be_zero"}
        if snapshot.taxonomy != self.taxonomy:
            return {
                "ok": False,
                "error": f"taxonomy_reference_scope_mismatch:expected={self.taxonomy}:actual={snapshot.taxonomy}",
            }
        snapshot = snapshot.identified()
        release = self.normalization_service.snapshot.version if normalization_release is None else normalization_release
        with session_scope() as session:
            require_registry_mode(session, "mp")
            return drafts.save_draft(
                session,
                snapshot,
                normalization_release=release,
                base_release=base_release,
            )

    def publish_draft(self, draft_id: str, *, mp_artifact: MpXpArtifact | None = None) -> dict:
        """Publish through the sole release path, optionally atomically storing its validated XP."""
        return publish_release(
            draft_id,
            normalization_release=lambda: self.normalization_service.snapshot.version,
            embedding_client=self._embedding_client,
            embedding_model=self._embedding_model,
            resolve_embedding_client=self._semantic_mode != "lexical",
            taxonomy=self.taxonomy,
            mp_artifact=mp_artifact,
        )

    def _search_service(self, snapshot: TaxonomySnapshot, *, build_semantic_index: bool) -> TaxonomySearchService:
        cache_key = (snapshot.content_hash, self._embedding_model)
        with self._search_services_lock:
            cached = self._search_services.get(cache_key)
            if cached is not None:
                return cached
            client = self._client() if build_semantic_index else None
            if not build_semantic_index or client is None:
                return TaxonomySearchService(
                    snapshot,
                    embedding_client=client,
                    embedding_model=self._embedding_model,
                    semantic_mode=self._semantic_mode,
                )
            vectors: dict[str, list[float]] = {}
            index_error = ""
            try:
                with session_scope() as session:
                    indexed = index_snapshot(
                        session,
                        snapshot,
                        client=client,
                        embedding_model=self._embedding_model,
                    )
                    if not indexed.get("ok"):
                        session.rollback()
                        index_error = str(indexed.get("error", "semantic_index_failed"))
                    else:
                        vectors = {
                            record.document_id: record.vector
                            for record in semantic_index.all_embeddings(session, self._embedding_model)
                        }
            except Exception as error:
                index_error = type(error).__name__
            service = TaxonomySearchService(
                snapshot,
                embedding_client=client,
                embedding_model=self._embedding_model,
                semantic_mode=self._semantic_mode,
                preloaded_vectors=vectors if not index_error else None,
                index_error=index_error,
            )
            if not index_error:
                self._search_services[cache_key] = service
            return service

    def prewarm(self) -> dict:
        """Build and cache the active snapshot's model-scoped search service and persistent vectors."""
        snapshot = self.load_active()
        service = self._search_service(snapshot, build_semantic_index=True)
        index_error = service._index_error
        if index_error:
            provider_mode = f"lexical_fallback:{index_error}"
        elif service.embedding_client is not None:
            provider_mode = "semantic"
        elif self._semantic_mode == "semantic":
            provider_mode = "lexical_fallback:embedding_client_unavailable"
        else:
            provider_mode = "lexical"
        result = {
            "ok": not index_error,
            "content_hash": snapshot.content_hash,
            "embedding_model": self._embedding_model,
            "indexed": len(service.documents),
            "provider_mode": provider_mode,
        }
        if index_error:
            result["error"] = index_error
        return result

    def search_taxonomy(
        self,
        query: str,
        kind: str = "",
        mode: SearchMode = "hybrid",
        limit: int = 12,
        detail: SearchDetail = "summary",
    ) -> dict:
        """Search every document in the selected active snapshot with compact responses."""
        snapshot = self.load_active()
        try:
            service = self._search_service(snapshot, build_semantic_index=bool(query) and mode in {"semantic", "hybrid"})
        except Exception as error:
            service = TaxonomySearchService(
                snapshot,
                embedding_model=self._embedding_model,
                semantic_mode="semantic",
                index_error=type(error).__name__,
            )
        return service.search_taxonomy(query, kind, mode, limit, detail)

    def search(
        self,
        query: str,
        kind: str = "",
        mode: SearchMode = "hybrid",
        limit: int = 12,
        detail: SearchDetail = "summary",
    ) -> dict:
        """Public search alias supporting exact, semantic and hybrid modes."""
        return self.search_taxonomy(query, kind, mode, limit, detail)

    def search_ordinary(
        self, query: str, kind: str = "", limit: int = 12, detail: SearchDetail = "summary",
    ) -> dict:
        """Run deterministic lexical/exact search without provider I/O."""
        return self.search_taxonomy(query, kind, "exact", limit, detail)

    def search_semantic(
        self, query: str, kind: str = "", limit: int = 12, detail: SearchDetail = "summary",
    ) -> dict:
        """Run persistent vector search with lexical degradation on failure."""
        return self.search_taxonomy(query, kind, "semantic", limit, detail)

    def search_hybrid(
        self, query: str, kind: str = "", limit: int = 12, detail: SearchDetail = "summary",
    ) -> dict:
        """Combine exact and persistent semantic scores over the complete corpus."""
        return self.search_taxonomy(query, kind, "hybrid", limit, detail)

    def get_taxonomy_field(self, name: str) -> TaxonomyField | None:
        """Inspect any active field, including optional and automatic fields."""
        return TaxonomySearchService(self.load_active(), semantic_mode="lexical").get_taxonomy_field(name)

    def get_taxonomy_values(self, field: str = "") -> list[TaxonomyValue]:
        """Read all active Enum values or those of one field."""
        return TaxonomySearchService(self.load_active(), semantic_mode="lexical").get_taxonomy_values(field)

    def get_taxonomy_categories(self, generic: str = "", high: str = "", low: str = "") -> list[TaxonomyCategory]:
        """Read and filter the complete active category hierarchy."""
        return TaxonomySearchService(self.load_active(), semantic_mode="lexical").get_taxonomy_categories(generic, high, low)

    def get_mapping_guidelines(self, detail: GuidelineDetail = "compact") -> str | dict[str, object]:
        """Read compact active mapping rules or the complete bundled guideline."""
        return TaxonomySearchService(self.load_active(), semantic_mode="lexical").get_mapping_guidelines(detail)

    def start_case(self, parser_id: str, raw: str, context: dict | None = None, *, case_id: str | None = None) -> dict:
        """Create an explicit taxonomy case for a controller-run LLM investigation."""
        from taxonomy_agent.services.cases import TaxonomyCaseService
        return TaxonomyCaseService(self).start_case(parser_id, raw, context, case_id=case_id)

    def get_case(self, case_id: str) -> dict | None:
        """Read one persistent case without changing it."""
        from taxonomy_agent.services.cases import TaxonomyCaseService
        return TaxonomyCaseService(self).get_case(case_id)

    def case_status(self, case_id: str) -> dict:
        """Derive the persistent case workspace and its current outstanding slots."""
        from taxonomy_agent.services.cases import TaxonomyCaseService
        return TaxonomyCaseService(self).case_status(case_id)

    def research(self, research_id: int) -> dict | None:
        """Read one durable per-run research record."""
        from taxonomy_agent.services.research import get_research
        return get_research(research_id)

    def research_list(self, parser_id: str = "", status: str = "", limit: int = 100) -> dict:
        """List durable research summaries for CLI and operators."""
        from taxonomy_agent.services.research import list_research
        return list_research(parser_id, status, limit)

    def feedback(self, status: str | None = "open") -> dict:
        """List taxonomy-owned capability feedback."""
        from taxonomy_agent.services.research import list_feedback
        items = list_feedback(status)
        return {"ok": True, "items": items, "total": len(items)}

    def inspect_normalization(self, parser_id: str, raw: str, context: dict | None = None) -> dict:
        """Build the sole agent input from actual normalization, parser metadata and lineage."""
        normalized = NormalizationResult.model_validate(self.normalization_service.normalize(parser_id, raw, context))
        if not normalized.ok or normalized.errors:
            return {
                "ok": False,
                "error": "taxonomy_observation_failed",
                "errors": normalized.errors or ["normalization_failed"],
                "normalization": normalized.model_dump(mode="json"),
                "observation": None,
                "taxonomy": self.taxonomy,
            }
        parser = next((item for item in self.normalization_service.parser_snapshot.parsers if item.parser_id == parser_id), None)
        if parser is None:
            return {
                "ok": False,
                "error": "taxonomy_observation_failed",
                "errors": [f"taxonomy_mapping_not_found:{parser_id}"],
                "normalization": normalized.model_dump(mode="json"),
                "observation": None,
                "taxonomy": self.taxonomy,
            }
        built = build_observation(
            normalized,
            parser_description=parser.description,
            family=parser.family,
            parser_release=self.normalization_service.parser_snapshot.version,
            normalization_release=self.normalization_service.snapshot.version,
            field_metadata=self.normalization_service.snapshot.normalization_fields,
        )
        composition = next(
            (
                profile
                for profile in self.normalization_service.snapshot.normalization_profiles
                if profile.parser_id == parser_id
            ),
            None,
        )
        composition = next(
            (
                profile
                for profile in self.normalization_service.snapshot.normalization_profiles
                if profile.parser_id == parser_id
            ),
            None,
        )
        return {
            "ok": built.ok,
            "errors": built.errors,
            "normalization": normalized.model_dump(mode="json"),
            "parser": {
                "parser_id": parser.parser_id,
                "family": parser.family,
                "description": parser.description,
                "formula": getattr(parser, "formula", ""),
                "formula_sha256": getattr(parser, "formula_sha256", ""),
                "parser_release": self.normalization_service.parser_snapshot.version,
                "normalization_release": self.normalization_service.snapshot.version,
            },
            "normalization_composition": (
                {
                    "mp_formula": composition.mp_formula,
                    "mp_capture_map": composition.mp_capture_map,
                }
                if composition is not None and composition.mp_formula
                else None
            ),
            "field_metadata": [
                field.model_dump(mode="json")
                for field in self.normalization_service.snapshot.normalization_fields
                if field.name in normalized.normalized
            ],
            "negative_evidence": list(parser.negative_evidence),
            "observation": built.observation.model_dump(mode="json") if built.observation is not None else None,
            "taxonomy": self.taxonomy,
        }

    def refresh_normalization_release(self, *, lease_fence: Callable[[], None] | None = None) -> dict:
        """Rebase stale mappings only when fresh evidence proves byte-identical events."""
        fence = lease_fence or (lambda: None)
        fence()
        active = self.load_active()
        normalization_release = self.normalization_service.snapshot.version
        stale = [item for item in active.mappings if item.normalization_release != normalization_release]
        if not stale:
            return {"ok": True, "status": "unchanged", "version": active.version, "refreshed_parsers": []}
        refreshed = []
        for definition in active.mappings:
            rebased = definition.model_copy(update={"normalization_release": normalization_release})
            evidence = []
            for case in definition.evidence:
                fence()
                normalized = NormalizationResult.model_validate(
                    self.normalization_service.normalize(
                        definition.parser_id,
                        case.input.raw_evidence,
                        case.input.context.model_dump(mode="json"),
                    )
                )
                if not normalized.ok or normalized.errors:
                    return {
                        "ok": False,
                        "error": "taxonomy_maintenance_failed",
                        "parser_id": definition.parser_id,
                        "errors": normalized.errors or ["normalization_failed"],
                    }
                parser = next(
                    (
                        item
                        for item in self.normalization_service.parser_snapshot.parsers
                        if item.parser_id == definition.parser_id
                    ),
                    None,
                )
                if parser is None:
                    return {
                        "ok": False,
                        "error": "taxonomy_maintenance_failed",
                        "parser_id": definition.parser_id,
                        "errors": ["parser_not_found"],
                    }
                built = build_observation(
                    normalized,
                    parser_description=parser.description,
                    family=parser.family,
                    parser_release=self.normalization_service.parser_snapshot.version,
                    normalization_release=normalization_release,
                    field_metadata=self.normalization_service.snapshot.normalization_fields,
                )
                if not built.ok or built.observation is None:
                    return {
                        "ok": False,
                        "error": "taxonomy_maintenance_failed",
                        "parser_id": definition.parser_id,
                        "errors": built.errors,
                    }
                mapped = apply_mapping(rebased, active, built.observation)
                if not mapped.ok or mapped.event != case.expected_event:
                    return {
                        "ok": False,
                        "error": "taxonomy_maintenance_failed",
                        "parser_id": definition.parser_id,
                        "expected_event": case.expected_event,
                        "actual_event": mapped.event,
                        "errors": mapped.errors,
                    }
                evidence.append(MappingEvidenceCase(
                    input=built.observation,
                    expected_event=case.expected_event,
                ))
            refreshed.append(rebased.model_copy(update={"evidence": evidence}))
        candidate = active.model_copy(update={
            "version": 0,
            "mappings": refreshed,
            "content_hash": "",
        }).identified()
        fence()
        saved = self.save_draft(
            candidate,
            normalization_release=normalization_release,
            base_release=active.version,
        )
        if not saved.get("ok"):
            return {"ok": False, "error": "taxonomy_maintenance_failed", "draft": saved}
        fence()
        published = self.publish_draft(saved["draft_id"])
        if not published.get("ok"):
            return {"ok": False, "error": "taxonomy_maintenance_failed", "publication": published}
        return {
            "ok": True,
            "status": "rebased",
            "version": published.get("version"),
            "refreshed_parsers": [item.parser_id for item in stale],
        }

    def _map_normalized(
        self,
        normalized: NormalizationResult,
        parser_release: int,
        normalization_release: int,
    ) -> MappingResult:
        if not normalized.ok or normalized.errors:
            return MappingResult(
                ok=False,
                event={},
                lineage=[],
                errors=normalized.errors or ["normalization_failed"],
                unmapped_normalized=[],
            )
        taxonomy = self.load_active()
        candidates = [item for item in taxonomy.mappings if item.parser_id == normalized.parser_id]
        definition = next(
            (item for item in candidates if item.normalization_release == normalization_release),
            None,
        )
        if definition is None:
            if candidates:
                pinned = max(item.normalization_release for item in candidates)
                error = f"stale_normalization_release:expected={pinned}:actual={normalization_release}"
            else:
                error = f"taxonomy_mapping_not_found:{normalized.parser_id}:{normalization_release}"
            return MappingResult(ok=False, event={}, lineage=[], errors=[error], unmapped_normalized=[])
        parser = next(
            (
                item
                for item in self.normalization_service.parser_snapshot.parsers
                if item.parser_id == normalized.parser_id
            ),
            None,
        )
        if parser is None:
            error = f"taxonomy_mapping_not_found:{normalized.parser_id}:{normalization_release}"
            return MappingResult(ok=False, event={}, lineage=[], errors=[error], unmapped_normalized=[])
        built = build_observation(
            normalized,
            parser_description=parser.description,
            family=parser.family,
            parser_release=parser_release,
            normalization_release=normalization_release,
            field_metadata=self.normalization_service.snapshot.normalization_fields,
        )
        if not built.ok or built.observation is None:
            return MappingResult(ok=False, event={}, lineage=[], errors=built.errors, unmapped_normalized=[])
        return apply_mapping(definition, taxonomy, built.observation)

    def map_normalized(
        self,
        normalization: NormalizationResult | dict,
        *,
        parser_release: int,
        normalization_release: int,
    ) -> MappingResult:
        """Map an existing normalized result while rejecting cross-release pipeline input."""
        normalized = NormalizationResult.model_validate(normalization)
        if not normalized.ok or normalized.errors:
            return self._map_normalized(normalized, parser_release, normalization_release)
        actual_parser_release = self.normalization_service.parser_snapshot.version
        if parser_release != actual_parser_release:
            error = f"parser_release_mismatch:expected={actual_parser_release}:actual={parser_release}"
            return MappingResult(ok=False, event={}, lineage=[], errors=[error], unmapped_normalized=[])
        actual_normalization_release = self.normalization_service.snapshot.version
        if normalization_release != actual_normalization_release:
            error = (
                "normalization_release_mismatch:"
                f"expected={actual_normalization_release}:actual={normalization_release}"
            )
            return MappingResult(ok=False, event={}, lineage=[], errors=[error], unmapped_normalized=[])
        return self._map_normalized(normalized, actual_parser_release, actual_normalization_release)

    def discover_semantic_input(
        self,
        normalization: NormalizationResult | dict,
        *,
        parser_release: int,
        normalization_release: int,
    ) -> dict:
        """Recover a complete semantic bundle only from exact prior evidence for the same RAW."""
        normalized = NormalizationResult.model_validate(normalization)
        mapped = self.map_normalized(
            normalized,
            parser_release=parser_release,
            normalization_release=normalization_release,
        )
        missing = [error for error in mapped.errors if error.startswith("missing_required_field:")]
        if mapped.ok or not missing or len(missing) != len(mapped.errors):
            return {
                "ok": False,
                "error": "taxonomy_semantic_input_not_proven",
                "capabilities": [],
                "mapping_errors": mapped.errors,
            }
        taxonomy = self.load_active()
        definition = next(
            (
                item
                for item in taxonomy.mappings
                if item.parser_id == normalized.parser_id and item.normalization_release == normalization_release
            ),
            None,
        )
        if definition is None:
            return {"ok": False, "error": "taxonomy_semantic_input_not_proven", "capabilities": []}

        capabilities: list[SemanticCapability] = []
        seen_sources: set[str] = set()
        for error in missing:
            target = error.split(":", 1)[1]
            rule = next((item for item in definition.mappings if item.target == target), None)
            if (
                rule is None
                or rule.source_kind != "normalized_field"
                or rule.source is None
                or rule.source in normalized.normalized
            ):
                return {
                    "ok": False,
                    "error": "taxonomy_semantic_input_not_proven",
                    "capabilities": [],
                    "mapping_errors": mapped.errors,
                }
            source = rule.source
            if source in seen_sources:
                continue
            candidates = [
                item
                for case in definition.evidence
                if case.input.raw_evidence == normalized.raw
                for item in case.input.normalized
                if item.name == source
            ]
            if not candidates:
                return {
                    "ok": False,
                    "error": "taxonomy_semantic_input_not_proven",
                    "capabilities": [],
                    "mapping_errors": mapped.errors,
                }
            first = candidates[0]
            if any(item.type != first.type or item.value != first.value for item in candidates[1:]):
                return {
                    "ok": False,
                    "error": "taxonomy_semantic_input_not_proven",
                    "capabilities": [],
                    "mapping_errors": mapped.errors,
                }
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
                    type(item.lineage.source_values.get(source_capture)) is not type(source_value)
                    or item.lineage.source_values.get(source_capture) != source_value
                    for item in candidates[1:]
                ):
                    return {
                        "ok": False,
                        "error": "taxonomy_semantic_input_not_proven",
                        "capabilities": [],
                        "mapping_errors": mapped.errors,
                    }
            capabilities.append(SemanticCapability(
                semantic_capability=source,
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
            seen_sources.add(source)
        if not capabilities:
            return {"ok": False, "error": "taxonomy_semantic_input_not_proven", "capabilities": []}
        return {
            "ok": True,
            "capabilities": [item.model_dump(mode="json") for item in capabilities],
            "taxonomy_release": taxonomy.version,
        }

    def map_raw(self, parser_id: str, raw: str, context: dict | None = None) -> MappingResult:
        """Explicit RAW convenience path; canonical callers provide NormalizationResult to map_normalized."""
        normalized = NormalizationResult.model_validate(self.normalization_service.normalize(parser_id, raw, context))
        parser_release = self.normalization_service.parser_snapshot.version
        normalization_release = self.normalization_service.snapshot.version
        return self._map_normalized(normalized, parser_release, normalization_release)
