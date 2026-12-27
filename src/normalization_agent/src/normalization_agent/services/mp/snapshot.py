"""Build complete MP parser contracts from owning Parser HTTP evidence, never from Native Registry."""

import copy
from collections import OrderedDict
import hashlib
import threading

import httpx

from normalization_agent.domain.mp.parser import MpParserDefinition, MpParserSnapshot
from normalization_agent.domain.models.registry import NormalizationSnapshot


def _failure(error: str, **details) -> tuple[None, dict]:
    return None, {"ok": False, "error": error, **details}


class MpEvidenceCache:
    """Bounded LRU for immutable validated formula metadata and exact observations, never active releases."""

    def __init__(self, max_entries: int = 8192):
        self._max_entries = max_entries
        self._items: OrderedDict[tuple, dict] = OrderedDict()
        self._lock = threading.RLock()

    def get(self, key: tuple) -> dict | None:
        with self._lock:
            value = self._items.get(key)
            if value is None:
                return None
            self._items.move_to_end(key)
            return copy.deepcopy(value)

    def put(self, key: tuple, value: dict) -> None:
        with self._lock:
            self._items[key] = copy.deepcopy(value)
            self._items.move_to_end(key)
            while len(self._items) > self._max_entries:
                self._items.popitem(last=False)


MP_EVIDENCE_CACHE = MpEvidenceCache()


def get_formula_metadata(
    *,
    parser_url: str,
    parser_id: str,
    formula_sha256: str,
    client: httpx.Client,
) -> tuple[dict | None, dict | None]:
    """Read and cache one immutable validated formula revision."""
    key = ("formula", parser_id, formula_sha256)
    cached = MP_EVIDENCE_CACHE.get(key)
    if cached is not None:
        return cached, None
    try:
        response = client.get(
            f"{parser_url.rstrip('/')}/v1/formulas/{formula_sha256}",
            params={"parser_id": parser_id},
        )
        formula = response.json()
    except (httpx.HTTPError, ValueError) as error:
        return _failure("normalization_maintenance_failed", exception_type=type(error).__name__)
    formula_bytes = formula.get("formula")
    if formula_response_is_invalid(response, formula, parser_id, formula_sha256, formula_bytes):
        return _failure("normalization_maintenance_failed", parser_id=parser_id, parser=formula)
    MP_EVIDENCE_CACHE.put(key, formula)
    return formula, None


def formula_response_is_invalid(response, formula: dict, parser_id: str, formula_sha256: str, formula_bytes) -> bool:
    return (
        response.status_code >= 400
        or not formula.get("ok")
        or formula.get("parser_id") != parser_id
        or formula.get("formula_sha256") != formula_sha256
        or not isinstance(formula_bytes, str)
        or hashlib.sha256(formula_bytes.encode("utf-8")).hexdigest() != formula_sha256
    )


def parse_observation(
    *,
    parser_url: str,
    parser_id: str,
    raw: str,
    formula_sha256: str,
    client: httpx.Client,
) -> tuple[dict | None, dict | None]:
    """Replay and cache one exact RAW observation at an immutable formula revision."""
    key = ("observation", parser_id, formula_sha256, hashlib.sha256(raw.encode("utf-8")).hexdigest())
    cached = MP_EVIDENCE_CACHE.get(key)
    if cached is not None:
        return cached, None
    try:
        response = client.post(
            f"{parser_url.rstrip('/')}/v1/parse",
            json={"raw": raw, "formula_sha256": formula_sha256},
        )
        parsed = response.json()
    except (httpx.HTTPError, ValueError) as error:
        return _failure("normalization_maintenance_failed", exception_type=type(error).__name__)
    if not parsed.get("ok"):
        return _failure(
            "mp_parser_formula_not_found",
            parser_id=parser_id,
            formula_sha256=formula_sha256,
            parser=parsed,
        )
    if (
        parsed.get("parser_id") != parser_id
        or parsed.get("formula_sha256") != formula_sha256
    ):
        return _failure("normalization_maintenance_failed", parser_id=parser_id, parser=parsed)
    MP_EVIDENCE_CACHE.put(key, parsed)
    return parsed, None


def build_mp_parser_snapshot(
    *,
    parser_url: str,
    parser_id: str,
    raw: str,
    formula_sha256: str,
    normalization_snapshot: NormalizationSnapshot,
    client: httpx.Client,
    current_observation: dict | None = None,
) -> tuple[MpParserSnapshot | None, dict | None]:
    """Fetch exact formula metadata and observations for the current parser and every active profile."""
    profiles = {profile.parser_id: profile for profile in normalization_snapshot.normalization_profiles}
    parser_ids = [*profiles, *([] if parser_id in profiles else [parser_id])]
    parsers = []
    base_url = parser_url.rstrip("/")
    for current_id in parser_ids:
        profile = profiles.get(current_id)
        revision = formula_sha256 if current_id == parser_id else (
            profile.parser_schema_version if profile is not None else ""
        )
        if not revision:
            return _failure("normalization_maintenance_failed", parser_id=current_id)
        formula, formula_error = get_formula_metadata(
            parser_url=base_url,
            parser_id=current_id,
            formula_sha256=revision,
            client=client,
        )
        if formula_error is not None:
            return None, formula_error
        assert formula is not None
        formula_bytes = formula["formula"]
        evidence_raws = sorted({case.raw for case in profile.evidence} if profile is not None else set())
        if current_id == parser_id:
            evidence_raws = sorted({*evidence_raws, raw})
        observations = {}
        for evidence_raw in evidence_raws:
            if current_id == parser_id and evidence_raw == raw and current_observation is not None:
                observations[evidence_raw] = current_observation
                continue
            observation, observation_error = parse_observation(
                parser_url=base_url,
                parser_id=current_id,
                raw=evidence_raw,
                formula_sha256=revision,
                client=client,
            )
            if observation_error is not None:
                return None, observation_error
            assert observation is not None
            observations[evidence_raw] = observation["observation"]
        anchor = raw if current_id == parser_id else evidence_raws[0]
        try:
            parsers.append(MpParserDefinition.from_observation(
                parser_id=current_id,
                family=formula["family"],
                description=formula.get("description") or "",
                negative_evidence=formula.get("negative_evidence") or [],
                formula_sha256=revision,
                formula=formula_bytes,
                raw=anchor,
                observation=observations[anchor],
                observations=observations,
            ))
        except ValueError as error:
            return _failure("normalization_maintenance_failed", parser_id=current_id, exception_type=type(error).__name__)
    return MpParserSnapshot.from_parsers(parsers), None
