# Dream — durable maintenance of Normalization Registry

Normalization Dream maintains only normalization behavior: normalize/replay,
transforms, lookups, profiles/components, independent golden validation,
semantic index, localization and draft cleanup. It does not edit Parser grammar,
agent code or tools, and it does not bypass `save_draft`/`publish_draft` validation.
The model never publishes directly; publication remains a controller operation.

## Review and apply

- **Review** is the existing deterministic, read-only `dream_report` analysis.
  A successful review must retain `read_only=true` and `can_apply=false`.
- **Apply** is the existing `agent.dream.run_dream` pipeline: optional
  evidence-backed discovery, behavioral compaction, parser-pin refresh,
  localization, semantic replay equivalence, full validation, controller
  publication, feedback processing and cleanup. No new mutation operation is
  introduced by the scheduler.
- Review and apply are independent durable runs and have independent baselines
  in `normalization_metadata` (`dream:baseline:review` and
  `dream:baseline:apply`). `RuntimeNormalization.dream` is only a review/apply
  executor, with no second trigger. CLI scheduling, due checks and persistence go
  through `entrypoints.dream_runner`, the single durable scheduler/run writer.

## Due triggers

`agent_core.DreamTrigger.due` evaluates both age and input volume. Material inputs
are fingerprints of:

- new or changed normalization profiles, including rules, bindings, parser pins,
  required/allowed fields, conflict policy and golden evidence;
- behavioral field type/allowed-value, transform, lookup and component changes;
- typed transformation requirement revisions;
- occurrences of open blocking feedback and actionable
  `extraction_requirement`/`unsupported_transform` feedback.

Descriptions and other localization-only changes are excluded from the material
fingerprint. Removal of a material entity is also a change. Review/apply baselines
advance only after `succeeded`; `failed`, `dead_letter` and `interrupted` leave the
corresponding baseline unchanged. A successful run saves the exact input state it
processed. Inputs arriving concurrently remain due; a publication made by the run
itself can therefore cause one honest follow-up evaluation.

A task has a stable `task_key` derived from its mode and changed input identities.
Each scheduling pass executes at most one attempt per task. Attempt numbers carry
across runs through `options.retry_of`; the default maximum is two. Retry delay
starts at 60 seconds, doubles, and is capped at 3600 seconds. `next_retry_at` is
honored between passes, never hidden inside an immediate retry loop. Dead-lettered
tasks require explicit force for a new chain; `--force` also bypasses retry time.

Pending/running rows carry an owner token and absolute lease expiry. Start,
heartbeat, terminal finish and recovery are compare-and-swap transitions on that
owner. Apply renews in the background and fences localization, draft save,
publication, feedback and cleanup; a stale worker cannot publish or advance a
baseline. Recovery fires at `lease_expires_at <= now` on every leader watch poll,
finalizes interrupted manifests/artifacts, and never lets the old owner finish.
The PostgreSQL advisory lock `normalization_dream_registry` prevents concurrent
scheduler leaders. Watch polling (`--interval-seconds`) is deliberately separate
from the Dream age threshold (`--max-age-seconds`).

## Statuses

- `pending`: durable row created, work not started;
- `running`: attempt owns a lease;
- `succeeded`: all required review/apply gates passed;
- `failed`: an attempt failed and may have a later retry;
- `dead_letter`: attempts exhausted; this is an honest terminal failure;
- `interrupted`: lease recovery found an abandoned attempt.

Only `succeeded` advances baselines. `options.pinned=true` affects artifact
retention, not task success.

## Provenance, traces and artifacts

Every scheduled run has a directory that is never removed by retention:

```text
tmp/normalization_dream_runs/<dream_run_id>/
  manifest.json
  dream.trace.jsonl
  tools.schema.json
  analysis.json                 # review
  application.json              # apply
  localization.trace.jsonl      # when localization executes
```

The manifest records task/mode/trigger/options/status, releases, code commit,
`worktree_dirty`, `source_snapshot_sha256`, system and observation prompt hashes,
tool schema hash, metrics and trace path. `tools.schema.json` contains the actual
schemas from normalization `build_tools`; an empty list is emitted only with the
explicit `no_parser_session` reason when no parser/session can be constructed.
Discovery and localization record visible system/user/model messages and model
metrics. JSONL does **not** contain raw HTTP requests or `reasoning_content`;
visible content, tool calls/results and usage metadata are not hidden reasoning.

`normalization_dream_runs` retains the legacy integer `id` and adds a unique UUID
identity, manifest/report, metrics, error, timestamps, lease and retry state.
`normalization_dream_artifacts` stores each artifact as gzip+base64 together with
SHA-256 and uncompressed byte size; reads verify both values before decoding.

After a terminal run, DB artifact payloads are pruned to the latest five
`succeeded` plus the latest five `failed`/`dead_letter`/`interrupted` runs. Pinned
runs are exempt. **Run metadata and the file archive are never deleted by this
retention.**

Read-only APIs are available on `RuntimeNormalization` and at module level in
`services.runtime`:

- `get_dream_run(id)` / `list_dream_runs(status, limit)`;
- `get_dream_artifact(id, kind)` / `list_dream_artifacts(id)`.

## CLI

```powershell
# One due review; use --force for an explicit manual run outside the schedule
normalization-dream --force

# Review + apply with discovery
normalization-dream --apply --discover --force

# Autonomous worker; poll and age thresholds are independent
normalization-dream --watch --apply --interval-seconds 60 --max-age-seconds 86400

# The same scheduler is available through the main CLI
normalization-agent dream --watch --apply --review-profiles 1 --max-attempts 2

normalization-agent dream-list --status succeeded
normalization-agent dream-show <dream_run_id>
normalization-agent dream-artifacts <dream_run_id>
normalization-agent dream-artifact <dream_run_id> dream_trace
```

Migrations `0006_dream_runs_artifacts` and `0007_ingestion_outbox` follow the
concurrency migration. 0006 is inspector-guarded because 0001 creates the current
Dream table object on an empty database; on a real legacy upgrade it adds columns,
backfills deterministic legacy UUID/task identities and maps `passed`/`ok` to
`succeeded`. Downgrade and re-upgrade preserve run rows.

## Persistent ingestion

The sibling `normalization-ingest` worker uses `normalization_ingestion_outbox`.
Its identity is the canonical hash of `parser_id`, `parser_release`, exact RAW and
validated `NormalizationContext`; expected output and task text do not widen the
identity. Statuses are `pending/running/covered/researched/failed/dead_letter`.
Claims are dialect-compatible conditional UPDATE CAS operations with owner tokens
and attempt predicates. Records are claimed just in time, not batch-prefetched.
The singleton advisory lock `normalization_ingestion_worker`, background heartbeat,
absolute-expiry recovery and conditional terminal writes fence stale workers. No
DB transaction remains open over parser/LLM work. Admission uses a PostgreSQL
transaction advisory lock or atomic SQLite `INSERT..SELECT` cap check; existing
records deduplicate even at the cap.

A record that normalizes successfully **and matches supplied expected output under
exact golden semantics** becomes `covered` without an LLM. Otherwise the worker
calls `AuthoringNormalization.research(save=True, publish=False)`. It reloads the
exact saved draft, validates its full golden suite and the ingested expected
output before any publication. Only then does it fence/renew the lease, reload the
active parser release, publish that same draft through the controller, and verify
the exact active version/content hash. A parser-release advance dead-letters the
pinned input immediately without publication or futile retry. Blocked/incomplete
work is never marked `researched`.

```powershell
# Enqueue + process once (synchronous normalization-agent ingest is unchanged)
normalization-ingest --parser-id test.auth "<exact RAW>"

# Enqueue without processing
normalization-ingest --parser-id test.auth --enqueue-only "<exact RAW>"

# Persistent worker and read-only inspection
normalization-ingest --watch --interval-seconds 5 --limit 100
normalization-ingest --list --status failed
normalization-ingest --show <ingestion_id>
```

Attempt-specific traces live at
`tmp/normalization_ingestion/<ingestion_id>/attempt-<attempt>-<owner>.trace.jsonl`
and carry `ingestion_id`, attempt and owner context. Read APIs are `get_ingestion(id)` and
`list_ingestion(status, limit)`. These traces likewise exclude raw HTTP requests
and `reasoning_content`.
