# Dream and persistent ingestion — Taxonomy Registry

Taxonomy maintenance works only with normalized observations and existing Native Factory or MP
registries. It does not edit Parser/Normalization definitions, agent code or tools. Every registry
change uses the ordinary validated draft/publication path; feedback is never closed merely because a
Dream run finished.

## Dream review and apply

- Review is deterministic and tool-less. It reports stale normalization pins and exact duplicate
  mappings with `read_only=true`, `can_apply=false`; open blocking feedback is an input signal, not an
  automatic repair instruction.
- MP apply runs only the existing `refresh_normalization_release` operation: every exact evidence case
  is normalized again, the complete event must remain identical, then the exact draft is published.
  Duplicate candidates are review-only.
- Factory review works on both initialized and empty registries. Empty Factory has base release 0 and
  no synthetic snapshot. No-op apply succeeds without creating a release. A stale Factory mapping fails
  honestly until a typed exact-evidence Factory rebase exists; Dream does not weaken its evidence gates.
- `agent_core.DreamTrigger` evaluates material registry changes, requirement revisions, blocking
  feedback and age. Review/apply have separate baselines per Native/MP registry. Only `succeeded`
  advances the exact processed state; concurrent changes remain due.

Each attempt has a stable task key and a new UUID `dream_run_id`. Statuses are
`pending/running/succeeded/failed/dead_letter/interrupted`. A scheduling pass executes at most one
attempt; retry delay starts at 60 seconds and doubles to 3600. The default is two attempts. `--force`
starts an explicit new chain and bypasses retry time. Pending/running rows use owner-token CAS leases,
background heartbeat and absolute-expiry recovery. Publication is fenced; a stale worker cannot finish
or advance a baseline. A registry-scoped advisory lock prevents concurrent scheduler leaders.

Run directories are never removed by retention:

```text
tmp/taxonomy_dream_runs/<dream_run_id>/
  manifest.json
  dream.trace.jsonl
  analysis.json       # review
  application.json    # apply
```

Migration 0011 adds `taxonomy_dream_runs` and `taxonomy_dream_artifacts`. Artifacts are gzip+base64 with
SHA-256 and byte-size verification. DB payloads retain the latest five succeeded and five failed/
dead-letter/interrupted runs; `pinned` runs are exempt. Run metadata and files are never deleted by this
retention.

```powershell
taxonomy-dream --mode native --force
taxonomy-dream --mode mp --taxonomy mp_siem_28.0 --apply --force
taxonomy-dream --mode native --watch --apply --interval-seconds 60
taxonomy-dream --list --status succeeded
taxonomy-dream --show <dream_run_id>
taxonomy-dream --artifacts <dream_run_id>
taxonomy-dream --artifact <dream_run_id> dream_trace
```

## Persistent typed ingestion

`taxonomy-ingest` uses `taxonomy_ingestion_outbox`; its consumer is the actual worker, not a placeholder
schema. Identity covers exact `NormalizationResult`, explicit Native/MP mode, parser and normalization
releases and, for Native, record metadata. Expected/task text does not redefine mapping semantics.
Statuses are `pending/running/covered/researched/failed/dead_letter`.

Admission deduplicates existing work before the backlog cap. Claims are just-in-time conditional UPDATE
CAS operations with owner tokens and attempt predicates. The singleton worker advisory lock, heartbeat,
absolute lease recovery and fenced final writes prevent stale owners from publishing or finishing. No
DB transaction remains open over LLM or official SDK work.

A successful deterministic map becomes `covered` without LLM. Only a missing mapping/artifact or a
supported Factory incompleteness enters ordinary authoring. Invalid normalized input and stale pinned
releases dead-letter immediately. Other failures honor bounded retry/backoff. `researched` requires all
of the following:

- an accepted submitted case and exact validated candidate;
- for MP, an exact saved draft plus a fresh independent official `rcc + normalizer-cli` validation of
  the submitted formula, controller publication and source `NormalizationResult` replay;
- for Factory, gated genesis/draft publication with a lease fence and typed source replay.

```powershell
# NormalizationResult can be inline JSON or @path/to/result.json.
taxonomy-ingest --mode mp --taxonomy mp_siem_28.0 --enqueue-only @normalized.json
taxonomy-ingest --mode native --record-id $record_id --tenant-id $tenant_id `
  --received-timestamp 2026-12-24T00:00:00Z --raw-reference raw/1 @normalized.json
taxonomy-ingest --mode native --watch --interval-seconds 5 --limit 100
taxonomy-ingest --mode mp --taxonomy mp_siem_28.0 --list --status failed
taxonomy-ingest --show <ingestion_id>
```

Attempt traces live at
`tmp/taxonomy_ingestion/<ingestion_id>/attempt-<attempt>-<owner>.trace.jsonl`. Full MP authoring still
requires configured official SDK files; no custom parser/interpreter or emulation is a substitute.
