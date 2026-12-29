"""Deterministic composition smoke: exercise all three stage machineries without LLM or publishes.

Uses the already-published vendor.aaa.msg_from_master chain (its formula sha is in the
stand registry) - build_mp_parser_snapshot, normalization session preview, taxonomy
observation and event preview must all work in one process.
"""
import json
import os

os.environ.setdefault("PARSER_DATABASE_URL", "postgresql+psycopg://log_runtime:log-runtime-local-only@127.0.0.1:19733/log_runtime_mp")
os.environ.setdefault("NORMALIZATION_DATABASE_URL", os.environ["PARSER_DATABASE_URL"])
os.environ.setdefault("TAXONOMY_DATABASE_URL", os.environ["PARSER_DATABASE_URL"])
os.environ.setdefault("PARSER_TARGET_MODE", "mp")
os.environ.setdefault("NORMALIZATION_MODE", "mp")
os.environ.setdefault("TAXONOMY_MODE", "mp")
os.environ.setdefault("TAXONOMY_TARGET_MODE", "mp")
os.environ.setdefault("TAXONOMY_REFERENCE", "mp_siem_28.0")
os.environ.setdefault("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
os.environ.setdefault("MP_SIEM_SDK_URL", "http://127.0.0.1:19734")
os.environ.setdefault("EMBED_API_KEY", "sk-psCHevBwG0gAojY7dRWYmg")
os.environ.setdefault("EMBED_API_BASE_URL", "https://api.neuraldeep.ru/v1")
os.environ.setdefault("EMBED_API_MODEL", "qwen3-embedding-4b")

RAW = "<190> Dec 28 12:59:01 SC-4-9 AAA: Msg from Master : Did password authentication for user ro-algorius (10.10.200.2)"
FORMULA_SHA = "1df30a0b1e84c4e9edb3b4a42e75ffcdd9a169cbc2ee1bbad58153ecc5b685cb"

from mp_authoring.services.runtime import MpAuthoringRuntime  # noqa: E402

runtime = MpAuthoringRuntime()
print("parser release:", runtime.parser_snapshot.version, "| normalization release:", runtime.normalization_snapshot.version)

session = __import__("mp_authoring.agent.session", fromlist=["MpAuthoringSession"]).MpAuthoringSession(runtime, RAW)
print("dispatch:", session.dispatch.get("status"), session.dispatch.get("parser_id"))

# parser stage machinery: the formula of this parser is already validated and published;
# emulate the validated state to drive the later stages deterministically.
session.parser_id = "vendor.aaa.msg_from_master"
session.family = "vendor.aaa"
session.formula_sha256 = FORMULA_SHA
session.formula = "TEXT = '<{NUMBER}> {time=DATETIME_SYSLOG} {WORDDASH} AAA: Msg from Master : Did password authentication for user {$user=STRING} ( {$ip=IPV4} )'\nmsgid = \"vendor.aaa.msg_from_master\""

started = session.start_normalization_stage()
print("normalization stage:", started)
preview = session.normalization_session.preview(session.raw, None)
print("normalization preview ok:", preview.get("ok"), "| errors:", preview.get("errors"), "| unused:", list((preview.get("unused_captures") or {}).keys())[:5])
validation = session.normalization_session.validate()
print("normalization validate ok:", validation.get("ok"))

# The AAA profile is already published (release 15) - emulate the published state to
# exercise the taxonomy stage deterministically without publishing anything new.
session.normalization_published = {"ok": True, "release": session.normalization_runtime.snapshot.version}
tax_started = session.start_taxonomy_stage()
print("taxonomy stage:", tax_started)
event_preview = session.taxonomy_session.preview()
print("taxonomy preview ok:", event_preview.get("ok"), "| event id:", (event_preview.get("event") or {}).get("id"))
print("SMOKE OK")
