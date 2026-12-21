from collections import OrderedDict
from copy import deepcopy
from threading import RLock

from parser_agent.config import Settings
from parser_agent.domain.models.issues import DispatchResult, ExecutionResult, ParserMatch
from parser_agent.domain.models import ParserDefinition, RegistrySnapshot

from .execute import execute_parser


ExecutionCache = dict[tuple[str, str], ExecutionResult]


class DispatchCache:
    def __init__(self, max_snapshots: int | None = None, max_results: int | None = None):
        settings = Settings.from_env(require_database=False)
        self.max_snapshots = max_snapshots or settings.dispatch_cache_snapshots
        self.max_results = max_results or settings.dispatch_cache_results
        self._hashes: OrderedDict[int, tuple[RegistrySnapshot, str]] = OrderedDict()
        self._results: OrderedDict[tuple[str, str, tuple[object, ...]], DispatchResult] = OrderedDict()
        self._lock = RLock()

    def content_hash(self, snapshot: RegistrySnapshot) -> str:
        identifier = id(snapshot)
        with self._lock:
            entry = self._hashes.get(identifier)
            if entry is not None and entry[0] is snapshot:
                self._hashes.move_to_end(identifier)
                return entry[1]
        content_hash = snapshot.content_hash()
        with self._lock:
            self._hashes[identifier] = (snapshot, content_hash)
            self._hashes.move_to_end(identifier)
            while len(self._hashes) > self.max_snapshots:
                self._hashes.popitem(last=False)
        return content_hash

    def get_or_compute(self, snapshot: RegistrySnapshot, raw: str, compute) -> DispatchResult:
        key = (
            self.content_hash(snapshot),
            raw,
            Settings.from_env(require_database=False).execution_fingerprint(),
        )
        with self._lock:
            if key in self._results:
                result = self._results[key]
                self._results.move_to_end(key)
                return deepcopy(result)
        result = compute()
        with self._lock:
            self._results[key] = result
            self._results.move_to_end(key)
            while len(self._results) > self.max_results:
                self._results.popitem(last=False)
        return deepcopy(result)

    def clear(self) -> None:
        with self._lock:
            self._hashes.clear()
            self._results.clear()


_DISPATCH_CACHE = DispatchCache()


def clear_dispatch_cache() -> None:
    _DISPATCH_CACHE.clear()


def _execute(
    snapshot: RegistrySnapshot,
    parser: ParserDefinition,
    raw: str,
    cache: ExecutionCache | None,
) -> ExecutionResult:
    if cache is None:
        return execute_parser(snapshot, parser, raw)
    key = (parser.parser_id, raw)
    if key not in cache:
        cache[key] = execute_parser(snapshot, parser, raw)
    return cache[key]


def _dispatch_uncached(
    snapshot: RegistrySnapshot,
    raw: str,
    execution_cache: ExecutionCache | None,
) -> DispatchResult:
    matches: list[ParserMatch] = []
    attempts = []
    for parser in snapshot.parsers:
        result = _execute(snapshot, parser, raw, execution_cache)
        if result["ok"]:
            matches.append({"parser_id": parser.parser_id, "result": result})
        else:
            attempts.append(result)
    if len(matches) == 1:
        return {
            "status": "covered",
            "ok": True,
            "parser_id": matches[0]["parser_id"],
            "result": matches[0]["result"],
        }
    if matches:
        return {
            "status": "ambiguous",
            "ok": False,
            "matches": matches,
            "error": "multiple_parsers_matched",
        }
    attempts.sort(key=lambda item: item["failed_stage"] if item["failed_stage"] is not None else -1, reverse=True)
    return {
        "status": "unknown",
        "ok": False,
        "matches": [],
        "error": "no_parser_matched",
        "diagnosis": attempts[0] if attempts else None,
    }


def dispatch(
    snapshot: RegistrySnapshot,
    raw: str,
    execution_cache: ExecutionCache | None = None,
) -> DispatchResult:
    return _DISPATCH_CACHE.get_or_compute(
        snapshot,
        raw,
        lambda: _dispatch_uncached(snapshot, raw, execution_cache),
    )


def execute_observation(snapshot: RegistrySnapshot, raw: str) -> dict:
    selected = dispatch(snapshot, raw)
    if selected["status"] == "covered":
        parser_id = selected.get("parser_id")
        result = selected.get("result")
        if parser_id is None or result is None:
            raise RuntimeError("covered dispatch without parser result")
        return {
            "status": "parsed",
            "dispatch_status": "covered",
            "ok": True,
            "raw": raw,
            "parser_id": parser_id,
            "result": result,
            "captures": result["captures"],
            "residual": result["residual"],
            "trace": result.get("trace", []),
            "error": None,
        }
    return {
        "status": "rejected",
        "dispatch_status": selected["status"],
        "ok": False,
        "raw": raw,
        "parser_id": selected.get("parser_id"),
        "captures": {},
        "residual": raw,
        "trace": [],
        "error": selected.get("error", "no_parser_matched"),
        "diagnosis": selected.get("diagnosis"),
        "matches": selected.get("matches", []),
    }
