"""Drive the full eurohim.log corpus through the MP stand (parser -> normalizer -> taxonomy).

Production semantics per owner decision (GOAL goal 1, 28.12):
- every line is dispatched individually (no family grouping, no masking, no
  representative selection);
- an unknown line is authored AS IS (the research receives the exact raw);
- the authoring queue is deduplicated only by the exact raw hash;
- after every publication the accumulated queue is re-dispatched, so sibling
  lines leave the queue through real dispatch, not through heuristics.

Append-only journal + state file: safe to re-run; per-line failures stay honest.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import httpx

PARSER = "http://127.0.0.1:19700"
NORM = "http://127.0.0.1:19701"
TAX = "http://127.0.0.1:19702"
CORPUS = Path(r"C:\Users\aa.bezkrovnyy\Downloads\test_agent\test_data_mp\eurohim.log")
JOURNAL = Path(r"C:\Users\aa.bezkrovnyy\Downloads\test_agent\tmp\eurohim_mp_journal.jsonl")
STATE = Path(r"C:\Users\aa.bezkrovnyy\Downloads\test_agent\tmp\eurohim_mp_state.json")
RESEARCH_TIMEOUT = 3700.0
FAST_TIMEOUT = 120.0
DISPATCH_TIMEOUT = 300.0
MAX_CYCLES = 40

_journal_lock = threading.Lock()


def log(message: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {message}", flush=True)


def journal(entry: dict) -> None:
    entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry}
    with _journal_lock:
        with JOURNAL.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"lines": {}}


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def post_json(url: str, payload: dict, timeout: float) -> dict:
    try:
        response = httpx.post(url, json=payload, timeout=timeout)
        return response.json()
    except (httpx.HTTPError, ValueError) as error:
        return {"ok": False, "error": "transport_failed", "exception_type": type(error).__name__}


def get_json(url: str, timeout: float = FAST_TIMEOUT) -> dict:
    try:
        response = httpx.get(url, timeout=timeout)
        return response.json()
    except (httpx.HTTPError, ValueError) as error:
        return {"ok": False, "error": "transport_failed", "exception_type": type(error).__name__}


def research_with_retries(url: str, payload: dict, *, label: str, key: str) -> dict:
    rate_limit_waits = 0
    incomplete_waits = 0
    transport_waits = 0
    while True:
        result = post_json(url, payload, RESEARCH_TIMEOUT)
        if result.get("ok"):
            return result
        error = result.get("error")
        exception = str(result.get("exception_type", ""))
        if "RateLimit" in exception and rate_limit_waits < 5:
            rate_limit_waits += 1
            log(f"[{key}] {label}: 429, backoff #{rate_limit_waits}")
            time.sleep(90)
            continue
        if error == "authoring_incomplete" and incomplete_waits < 2:
            incomplete_waits += 1
            log(f"[{key}] {label}: authoring_incomplete, retry #{incomplete_waits}")
            time.sleep(20)
            continue
        if error in ("transport_failed", "mp_parser_formula_unavailable") and transport_waits < 3:
            transport_waits += 1
            log(f"[{key}] {label}: transport, retry #{transport_waits}")
            time.sleep(30)
            continue
        return result


def read_corpus() -> list[str]:
    lines = []
    for raw in CORPUS.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.rstrip("\r\n")
        # Owner-confirmed data artifact (29.12): some file lines carry a literal
        # backslash-n tail (escaped-newline from the capture tool), the real log
        # line ends before it. Strip the artifact, dispatch the real bytes.
        if line.endswith("\\n"):
            line = line[:-2]
        if line.strip():
            lines.append(line)
    return lines


def dispatch_all(lines: list[str]) -> tuple[list[dict], list[int]]:
    items: list[dict] = []
    for start in range(0, len(lines), 100):
        chunk = lines[start:start + 100]
        result = post_json(f"{PARSER}/v1/parse/batch", {"raws": chunk}, DISPATCH_TIMEOUT)
        chunk_items = result.get("items") or []
        if len(chunk_items) != len(chunk):
            log(f"dispatch MISMATCH at {start}: {len(chunk_items)} items for {len(chunk)} lines; response: {json.dumps(result, ensure_ascii=False)[:300]}")
        items.extend(chunk_items)
    uncovered = []
    for index in range(len(lines)):
        item = items[index] if index < len(items) else None
        if not (item and item.get("ok") and item.get("status") == "covered"):
            uncovered.append(index)
    return items, uncovered


def author_line(raw: str, key: str) -> dict:
    log(f"[{key}] authoring this exact line: {raw[:90]}")
    research = research_with_retries(f"{PARSER}/v1/research", {"raw": raw}, label="parser_research", key=key)
    if not research.get("ok"):
        log(f"[{key}] parser research FAILED: {research.get('error')} {research.get('exception_type', '')}")
        return {"ok": False, "stage": "parser_research", "error": research.get("error"), "detail": research}
    parser_id = research.get("parser", {}).get("parser_id") or research.get("response", {}).get("parser_id")
    family = research.get("parser", {}).get("family") or research.get("response", {}).get("family")
    formula_sha = research.get("formula_sha256") or research.get("parser", {}).get("formula_sha256")
    observation = research.get("parser", {}).get("observation") or {}
    log(f"[{key}] parser OK: {parser_id} family={family} sha={str(formula_sha)[:12]}")

    norm_research = research_with_retries(
        f"{NORM}/v1/research",
        {
            "raw": raw,
            "parser_id": parser_id,
            "parser_family": family,
            "parser_formula_sha256": formula_sha,
            "captures": observation,
        },
        label="normalization_research",
        key=key,
    )
    if not norm_research.get("ok"):
        log(f"[{key}] normalization research FAILED: {norm_research.get('error')} {norm_research.get('exception_type', '')}")
        return {"ok": False, "stage": "normalization_research", "error": norm_research.get("error"), "detail": norm_research, "parser_id": parser_id}
    norm_release = (norm_research.get("publish") or {}).get("version") or norm_research.get("active_release")
    if norm_release is None:
        norm_release = get_json(f"{NORM}/v1/registry/summary").get("release")
    log(f"[{key}] normalization OK: release={norm_release}")

    normalize = post_json(
        f"{NORM}/v1/normalize",
        {
            "raw": raw,
            "parser_id": parser_id,
            "parser_family": family,
            "parser_formula_sha256": formula_sha,
            "captures": observation,
        },
        FAST_TIMEOUT,
    )
    if not normalize.get("ok") or not normalize.get("normalized"):
        log(f"[{key}] normalize FAILED: {normalize.get('error')}")
        return {"ok": False, "stage": "normalize", "error": normalize.get("error"), "detail": normalize, "parser_id": parser_id}
    normalization_payload = {k: v for k, v in normalize.items() if k not in ("parser_release", "normalization_release")}
    map_payload = {
        "normalization": normalization_payload,
        "parser_release": 0,
        "normalization_release": normalize.get("normalization_release", norm_release),
        "parser_formula_sha256": formula_sha,
    }

    mapped = post_json(f"{TAX}/v1/map", map_payload, FAST_TIMEOUT)
    if not mapped.get("ok"):
        if not any("taxonomy_mapping_not_found" in str(error) for error in mapped.get("errors", [])):
            log(f"[{key}] map FAILED: {mapped.get('errors')}")
            return {"ok": False, "stage": "map", "error": mapped.get("errors"), "detail": mapped, "parser_id": parser_id}
        tax_research = research_with_retries(f"{TAX}/v1/research", map_payload, label="taxonomy_research", key=key)
        if not tax_research.get("ok"):
            log(f"[{key}] taxonomy research FAILED: {tax_research.get('error')}")
            return {"ok": False, "stage": "taxonomy_research", "error": tax_research.get("error"), "detail": tax_research, "parser_id": parser_id}
        log(f"[{key}] taxonomy OK: release={(tax_research.get('publish') or {}).get('version')}")
        mapped = post_json(f"{TAX}/v1/map", map_payload, FAST_TIMEOUT)
        if not mapped.get("ok"):
            log(f"[{key}] final map FAILED: {mapped.get('errors')}")
            return {"ok": False, "stage": "final_map", "error": mapped.get("errors"), "detail": mapped, "parser_id": parser_id}
    event = mapped.get("event") or {}
    log(f"[{key}] EVENT OK: {len(event)} fields, id={event.get('id')}")
    return {
        "ok": True,
        "parser_id": parser_id,
        "family": family,
        "formula_sha256": formula_sha,
        "normalization_release": normalize.get("normalization_release", norm_release),
        "taxonomy_release": mapped.get("taxonomy_release"),
        "event_fields": len(event),
        "event_id": event.get("id"),
    }


def main() -> None:
    log("driver start (per-line production semantics)")
    lines = read_corpus()
    log(f"corpus: {len(lines)} non-empty lines")
    state = load_state()
    lines_state = state.setdefault("lines", {})

    for cycle in range(1, MAX_CYCLES + 1):
        items, uncovered = dispatch_all(lines)
        log(f"cycle {cycle}: covered={len(lines) - len(uncovered)} uncovered={len(uncovered)}")
        journal({"stage": "dispatch", "cycle": cycle, "covered": len(lines) - len(uncovered), "uncovered": len(uncovered)})
        if not uncovered:
            log("ALL LINES COVERED")
            break
        queue: list[tuple[str, int]] = []
        seen: set[str] = set()
        for index in uncovered:
            digest = hashlib.sha256(lines[index].encode("utf-8")).hexdigest()
            if digest in seen:
                continue
            seen.add(digest)
            item = items[index] if index < len(items) else {}
            if item.get("status") == "ambiguous":
                # two published formulas match this exact raw: per-line research
                # cannot narrow the other parser (submit replays this raw and
                # either fails positive replay or stays ambiguous) - terminal.
                if lines_state.get(digest, {}).get("status") != "ambiguous":
                    lines_state[digest] = {
                        "status": "ambiguous",
                        "raw": lines[index][:160],
                        "matches": [m.get("parser_id") for m in item.get("matches", [])],
                    }
                    journal({"stage": "ambiguous", "sha256": digest, "matches": lines_state[digest]["matches"]})
                continue
            queue.append((digest, index))
        pending = [
            (digest, index)
            for digest, index in queue
            if lines_state.get(digest, {}).get("status") not in ("done", "ambiguous")
            and lines_state.get(digest, {}).get("attempts", 0) < 3
        ]
        if not pending:
            log("no retryable lines left in queue; stopping (failures go to complete_chain)")
            break
        digest, index = pending[0]
        raw = lines[index]
        log(f"cycle {cycle}: authoring queue head ({len(pending)} unique pending, {len(uncovered)} uncovered lines)")
        result = author_line(raw, digest[:12])
        status = "done" if result.get("ok") else "failed"
        lines_state[digest] = {
            "status": status,
            "attempts": lines_state.get(digest, {}).get("attempts", 0) + 1,
            "raw": raw[:160],
            "parser_id": result.get("parser_id"),
            "stage": result.get("stage"),
            "error": result.get("error"),
        }
        save_state(state)
        journal({
            "stage": "line",
            "sha256": digest,
            "status": status,
            "result": {k: v for k, v in result.items() if k != "detail"},
            "detail": json.dumps(result.get("detail"), ensure_ascii=False, default=str)[:1500],
        })
        log(f"[{digest[:12]}] -> {status} ({result.get('stage')})")

    items, uncovered = dispatch_all(lines)
    covered = len(lines) - len(uncovered)
    log(f"FINAL: covered {covered}/{len(lines)} lines; uncovered {len(uncovered)}")
    done_parsers = sorted({v.get("parser_id") for v in lines_state.values() if v.get("parser_id")})
    log(f"parsers authored: {done_parsers}")
    journal({"stage": "final", "covered": covered, "total": len(lines), "parsers": done_parsers})
    log("driver stop")


if __name__ == "__main__":
    main()
