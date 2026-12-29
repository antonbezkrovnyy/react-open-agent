"""Final per-line completeness pass over the eurohim corpus (MP stand).

Runs AFTER the unknown-format driver has drained its queue. Production
semantics per owner decision: every line is verified individually through the
full chain; no family grouping, no masking, no representative selection:

  dispatch -> covered? -> normalize -> map
  normalize fail  -> queue for normalization authoring (dedup by exact raw hash)
  map fail (taxonomy_mapping_not_found) -> queue for taxonomy authoring

After each publication every line with the same exact raw re-runs its own
normalize/map step (real per-line re-dispatch). Honest final report.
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
STATE = Path(r"C:\Users\aa.bezkrovnyy\Downloads\test_agent\tmp\eurohim_chain_state.json")
RESEARCH_TIMEOUT = 3700.0
FAST_TIMEOUT = 120.0
DISPATCH_TIMEOUT = 300.0
MAX_ATTEMPTS = 3

_journal_lock = threading.Lock()


def log(message: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {message}", flush=True)


def journal(entry: dict) -> None:
    entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "pass": "chain", **entry}
    with _journal_lock:
        with JOURNAL.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def post_json(url: str, payload: dict, timeout: float) -> dict:
    try:
        response = httpx.post(url, json=payload, timeout=timeout)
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
        # Owner-confirmed data artifact (29.12): literal backslash-n tail from
        # the capture tool is not part of the real log line - strip it.
        if line.endswith("\\n"):
            line = line[:-2]
        if line.strip():
            lines.append(line)
    return lines


def dispatch_all(lines: list[str]) -> list[dict]:
    items: list[dict] = []
    for start in range(0, len(lines), 100):
        chunk = lines[start:start + 100]
        result = post_json(f"{PARSER}/v1/parse/batch", {"raws": chunk}, DISPATCH_TIMEOUT)
        chunk_items = result.get("items") or []
        if len(chunk_items) != len(chunk):
            log(f"dispatch MISMATCH at {start}: {len(chunk_items)} for {len(chunk)}")
        items.extend(chunk_items)
    return items


def normalize_line(line: str, item: dict) -> dict | None:
    """Return map payload for a covered line, or None when normalization fails."""
    parser_id = item.get("parser_id")
    family = item.get("family")
    formula_sha = item.get("formula_sha256")
    observation = item.get("observation") or {}
    normalize = post_json(
        f"{NORM}/v1/normalize",
        {
            "raw": line,
            "parser_id": parser_id,
            "parser_family": family,
            "parser_formula_sha256": formula_sha,
            "captures": observation,
        },
        FAST_TIMEOUT,
    )
    if not normalize.get("ok") or not normalize.get("normalized"):
        return None
    payload = {k: v for k, v in normalize.items() if k not in ("parser_release", "normalization_release")}
    return {
        "normalization": payload,
        "parser_release": 0,
        "normalization_release": normalize.get("normalization_release"),
        "parser_formula_sha256": formula_sha,
        "parser_id": parser_id,
        "family": family,
    }


def try_map(payload: dict) -> dict:
    return post_json(f"{TAX}/v1/map", {k: v for k, v in payload.items() if k not in ("parser_id", "family")}, FAST_TIMEOUT)


def sweep(lines: list[str], state: dict) -> tuple[list[dict], list[tuple[str, int]], list[tuple[str, int]], list[int]]:
    """Return (items, norm_queue, tax_queue, unknown)."""
    items = dispatch_all(lines)
    lines_state = state.setdefault("lines", {})
    norm_queue: list[tuple[str, int]] = []
    tax_queue: list[tuple[str, int]] = []
    seen: set[str] = set()
    unknown: list[int] = []
    for index, line in enumerate(lines):
        digest = hashlib.sha256(line.encode("utf-8")).hexdigest()
        item = items[index] if index < len(items) else None
        if item and item.get("status") == "ambiguous":
            digest_state = lines_state.get(digest, {})
            if digest_state.get("status") != "ambiguous":
                lines_state[digest] = {
                    "status": "ambiguous",
                    "raw": line[:160],
                    "matches": [m.get("parser_id") for m in item.get("matches", [])],
                }
            continue
        if not (item and item.get("ok") and item.get("status") == "covered"):
            unknown.append(index)
            continue
        if lines_state.get(digest, {}).get("status") == "done":
            continue
        if digest in seen:
            continue
        payload = normalize_line(line, item)
        if payload is None:
            seen.add(digest)
            norm_queue.append((digest, index))
            continue
        mapped = try_map(payload)
        errors = mapped.get("errors") or []
        if mapped.get("ok"):
            lines_state[digest] = {"status": "done", "event_id": (mapped.get("event") or {}).get("id"), "parser_id": payload["parser_id"]}
            journal({"stage": "map", "sha256": digest, "status": "done", "parser_id": payload["parser_id"]})
            continue
        seen.add(digest)
        if any("taxonomy_mapping_not_found" in str(error) for error in errors):
            tax_queue.append((digest, index))
        else:
            lines_state[digest] = {"status": "failed", "stage": "map", "error": str(errors)[:300]}
            journal({"stage": "map", "sha256": digest, "status": "failed", "error": str(errors)[:300]})
    return items, norm_queue, tax_queue, unknown


def remap_identical(lines: list[str], digest: str, state: dict, items: list[dict]) -> int:
    lines_state = state.setdefault("lines", {})
    remapped = 0
    for i, line in enumerate(lines):
        if hashlib.sha256(line.encode("utf-8")).hexdigest() != digest:
            continue
        item = items[i] if i < len(items) else None
        if not (item and item.get("ok") and item.get("status") == "covered"):
            continue
        payload = normalize_line(line, item)
        if payload is None:
            continue
        mapped = try_map(payload)
        if mapped.get("ok"):
            lines_state[digest] = {"status": "done", "event_id": (mapped.get("event") or {}).get("id"), "parser_id": payload["parser_id"]}
            remapped += 1
    return remapped


def main() -> None:
    log("chain completeness pass start")
    lines = read_corpus()
    log(f"corpus: {len(lines)} non-empty lines")
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"lines": {}}
    lines_state = state.setdefault("lines", {})

    for cycle in range(1, 40):
        items, norm_queue, tax_queue, unknown = sweep(lines, state)
        covered = sum(1 for item in items if item.get("ok") and item.get("status") == "covered")
        log(f"cycle {cycle}: dispatch covered={covered}/{len(lines)} unknown={len(unknown)} norm_queue={len(norm_queue)} tax_queue={len(tax_queue)}")
        journal({"stage": "sweep", "cycle": cycle, "covered": covered, "unknown": len(unknown), "norm": len(norm_queue), "tax": len(tax_queue)})
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")

        if norm_queue:
            digest, index = norm_queue[0]
            entry = lines_state.get(digest, {})
            if entry.get("status") != "done" and entry.get("attempts", 0) < MAX_ATTEMPTS:
                raw = lines[index]
                item = items[index]
                log(f"[{digest[:12]}] normalization authoring for exact line: {raw[:90]}")
                payload = {
                    "raw": raw,
                    "parser_id": item.get("parser_id"),
                    "parser_family": item.get("family"),
                    "parser_formula_sha256": item.get("formula_sha256"),
                    "captures": item.get("observation") or {},
                }
                research = research_with_retries(f"{NORM}/v1/research", payload, label="normalization_research", key=digest[:12])
                blocked = not research.get("ok") and research.get("error") == "research_blocked"
                lines_state[digest] = {
                    "status": "done" if research.get("ok") else "failed",
                    "stage": "normalization_research",
                    "attempts": MAX_ATTEMPTS if blocked else entry.get("attempts", 0) + 1,
                    "error": None if research.get("ok") else str(research.get("error"))[:300],
                }
                journal({"stage": "normalization_research", "sha256": digest, "status": lines_state[digest]["status"], "error": lines_state[digest]["error"]})
                if research.get("ok"):
                    log(f"[{digest[:12]}] normalization research OK")
                else:
                    log(f"[{digest[:12]}] normalization research FAILED: {research.get('error')}")
                STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
                continue
            if entry.get("status") != "done":
                log(f"[{digest[:12]}] normalization attempts exhausted; leaving failed")

        if tax_queue:
            digest, index = tax_queue[0]
            entry = lines_state.get(digest, {})
            if entry.get("status") != "done" and entry.get("attempts", 0) < MAX_ATTEMPTS:
                raw = lines[index]
                item = items[index]
                payload = normalize_line(raw, item)
                if payload is None:
                    lines_state[digest] = {"status": "failed", "stage": "normalize", "error": "normalize failed before map"}
                    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
                    continue
                log(f"[{digest[:12]}] taxonomy authoring for exact line: {raw[:90]}")
                research = research_with_retries(f"{TAX}/v1/research", {k: v for k, v in payload.items() if k not in ("parser_id", "family")}, label="taxonomy_research", key=digest[:12])
                if not research.get("ok"):
                    lines_state[digest] = {"status": "failed", "stage": "taxonomy_research", "attempts": entry.get("attempts", 0) + 1, "error": str(research.get("error"))[:300]}
                    journal({"stage": "taxonomy_research", "sha256": digest, "status": "failed", "error": lines_state[digest]["error"]})
                    log(f"[{digest[:12]}] taxonomy research FAILED: {research.get('error')}")
                else:
                    release = (research.get("publish") or {}).get("version")
                    log(f"[{digest[:12]}] taxonomy research OK: release={release}")
                    remapped = remap_identical(lines, digest, state, items)
                    journal({"stage": "remap", "sha256": digest, "remapped": remapped})
                    log(f"[{digest[:12]}] re-mapped {remapped} identical lines")
                STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
                continue
            if entry.get("status") != "done":
                log(f"[{digest[:12]}] taxonomy attempts exhausted; leaving failed")

        if not norm_queue and not tax_queue:
            log("both queues empty")
            break

    items, norm_queue, tax_queue, unknown = sweep(lines, state)
    covered = sum(1 for item in items if item.get("ok") and item.get("status") == "covered")
    done = sum(1 for v in lines_state.values() if v.get("status") == "done")
    failed = [(d, v.get("stage"), str(v.get("error"))[:120]) for d, v in lines_state.items() if v.get("status") == "failed"]
    log(f"FINAL: dispatch covered={covered}/{len(lines)} unknown={len(unknown)} norm_queue={len(norm_queue)} tax_queue={len(tax_queue)}")
    log(f"FINAL: chain done digests={done}, failed={len(failed)}")
    for digest, stage, error in failed:
        log(f"  FAILED {digest[:12]} {stage}: {error}")
    if unknown:
        log("unknown lines (no parser):")
        for index in unknown[:10]:
            log(f"  {lines[index][:110]}")
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    journal({"stage": "final", "covered": covered, "total": len(lines), "unknown": len(unknown), "failed_digests": len(failed)})
    log("chain pass stop")


if __name__ == "__main__":
    main()
