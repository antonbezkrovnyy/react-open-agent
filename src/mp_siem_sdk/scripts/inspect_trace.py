"""Print bounded metadata and the last events of one agent trace by ID."""

import json
import os
import urllib.request

trace_id = os.environ["TRACE_ID"]
port = int(os.getenv("AGENT_TRACE_PORT", "8800"))
with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/traces/{trace_id}", timeout=30) as response:
    payload = json.load(response)
trace = payload.get("trace", {})
events = trace.get("events") or trace.get("trajectory") or trace.get("items") or []
print(json.dumps({
    "payload_keys": list(payload),
    "trace_keys": list(trace),
    "trace_id": trace.get("trace_id"),
    "status": trace.get("status"),
    "event_count": len(events),
    "last_events": events[-12:],
    "trace_preview": None if events else trace.get("content", "")[-6000:],
}, ensure_ascii=False, indent=2, default=str)[:12000])
