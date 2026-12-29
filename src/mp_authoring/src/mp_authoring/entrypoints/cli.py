"""CLI: run one raw or a whole corpus through the one-agent MP contour."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

DEFAULT_DATABASE_URL = "postgresql+psycopg://log_runtime:log-runtime-local-only@127.0.0.1:19733/log_runtime_mp"


def _ensure_env() -> None:
    for key in ("PARSER_DATABASE_URL", "NORMALIZATION_DATABASE_URL", "TAXONOMY_DATABASE_URL"):
        os.environ.setdefault(key, DEFAULT_DATABASE_URL)
    os.environ.setdefault("PARSER_TARGET_MODE", "mp")
    os.environ.setdefault("NORMALIZATION_MODE", "mp")
    os.environ.setdefault("TAXONOMY_MODE", "mp")
    os.environ.setdefault("TAXONOMY_TARGET_MODE", "mp")
    os.environ.setdefault("TAXONOMY_REFERENCE", "mp_siem_28.0")
    os.environ.setdefault("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    os.environ.setdefault("MP_SIEM_SDK_URL", "http://127.0.0.1:19734")
    os.environ.setdefault("MP_SIEM_SDK_TIMEOUT_SECONDS", "120")
    os.environ.setdefault("MP_SIEM_SDK_OVERALL_TIMEOUT_SECONDS", "300")
    os.environ.setdefault("EMBED_API_BASE_URL", "https://api.neuraldeep.ru/v1")
    os.environ.setdefault("EMBED_API_MODEL", "qwen3-embedding-4b")


def _read_corpus(path: Path) -> list[str]:
    lines = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.rstrip("\r\n")
        # Owner-confirmed data artifact (29.12): literal backslash-n tail from the capture
        # tool is not part of the real log line - strip it.
        if line.endswith("\\n"):
            line = line[:-2]
        if line.strip():
            lines.append(line)
    return lines


def _run_raw(runtime, model, raw: str, state: dict) -> dict:
    from mp_authoring.agent.loop import run_chain
    from mp_authoring.agent.session import MpAuthoringSession

    session = MpAuthoringSession(runtime, raw)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    result = run_chain(session, model)
    state.setdefault("lines", {})[digest] = {
        "status": "done" if result.get("ok") else "failed",
        "parser_id": (session.published or {}).get("parser_id"),
        "error": result.get("error"),
        "budget": result.get("budget"),
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(prog="mp-authoring")
    sub = parser.add_subparsers(dest="command", required=True)
    run_raw = sub.add_parser("run-raw", help="author one raw through the whole chain")
    run_raw.add_argument("raw")
    run_corpus = sub.add_parser("run-corpus", help="dispatch a corpus and author unknown lines per-line")
    run_corpus.add_argument("corpus")
    args = parser.parse_args()

    _ensure_env()
    from mp_authoring.services.runtime import MpAuthoringRuntime

    runtime = MpAuthoringRuntime()
    from parser_agent.agent.model import make_model

    model = make_model()

    if args.command == "run-raw":
        state: dict = {}
        result = _run_raw(runtime, model, args.raw, state)
        print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
        return

    lines = _read_corpus(Path(args.corpus))
    state: dict = {"lines": {}}
    journal_path = Path("tmp/mp_authoring_journal.jsonl")
    journal_path.parent.mkdir(parents=True, exist_ok=True)

    def journal(entry: dict) -> None:
        with journal_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry}, ensure_ascii=False) + "\n")

    for cycle in range(1, 30):
        items = []
        for start in range(0, len(lines), 100):
            chunk = lines[start:start + 100]
            dispatched = runtime.parser_dispatch.execute_observations(chunk)
            items.extend(dispatched)
        uncovered = [index for index, item in enumerate(items) if not (item.get("ok") and item.get("status") == "covered")]
        covered = len(lines) - len(uncovered)
        print(f"cycle {cycle}: covered={covered}/{len(lines)} uncovered={len(uncovered)}", flush=True)
        journal({"stage": "dispatch", "cycle": cycle, "covered": covered, "total": len(lines)})
        queue: list[tuple[str, int]] = []
        seen: set[str] = set()
        for index in uncovered:
            digest = hashlib.sha256(lines[index].encode("utf-8")).hexdigest()
            if digest in seen or state["lines"].get(digest, {}).get("status") == "done":
                continue
            seen.add(digest)
            item = items[index] if index < len(items) else {}
            if item.get("status") == "ambiguous":
                state["lines"][digest] = {"status": "ambiguous", "matches": [m.get("parser_id") for m in item.get("matches", [])]}
                journal({"stage": "ambiguous", "sha256": digest})
                continue
            queue.append((digest, index))
        if not queue:
            print("queue empty", flush=True)
            break
        digest, index = queue[0]
        print(f"[{digest[:12]}] authoring: {lines[index][:100]}", flush=True)
        result = _run_raw(runtime, model, lines[index], state)
        journal({"stage": "line", "sha256": digest, "status": state["lines"][digest]["status"], "result": {k: v for k, v in result.items() if k != "published"}})
        print(f"[{digest[:12]}] -> {state['lines'][digest]['status']} {result.get('error')}", flush=True)
        Path("tmp/mp_authoring_state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")

    items = []
    for start in range(0, len(lines), 100):
        items.extend(runtime.parser_dispatch.execute_observations(lines[start:start + 100]))
    covered = sum(1 for item in items if item.get("ok") and item.get("status") == "covered")
    ambiguous = sum(1 for item in items if item.get("status") == "ambiguous")
    unknown = sum(1 for item in items if item.get("status") == "unknown")
    parsers = sorted({(item or {}).get("parser_id") for item in items if item.get("parser_id")})
    print(f"FINAL: covered={covered}/{len(lines)} ambiguous={ambiguous} unknown={unknown}", flush=True)
    print(f"parsers: {parsers}", flush=True)
    journal({"stage": "final", "covered": covered, "total": len(lines), "parsers": parsers})
    Path("tmp/mp_authoring_state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
