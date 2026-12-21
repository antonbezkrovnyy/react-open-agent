# rule-orchestration

Deterministic coordinated-rule contracts for one target-neutral `SemanticRuleSpec`, its
independently validated Native variant and its MP SIEM 28.0 variant. This package has no LLM
loop, database, target publication path or target runtime.

Встроенный MP AST используется только для deterministic RuBackup lowering и не является полным
XP parser или универсальным валидатором. Для произвольных MP-правил используется независимый
`src/mp_siem_sdk`: `rcc` и `normalizer-cli` являются источником истины по синтаксису и исполнению.

## RuBackup 603 bundle and MP formula

Для одного combined offline run Native + MP:

```python
from rule_orchestration import render_mp_formula, replay_synthetic_rubackup_603

bundle = replay_synthetic_rubackup_603()
formula_xp = render_mp_formula(bundle)
```

Если нужен только bundle со статически провалидированным MP-артефактом без Native replay:

```python
from rule_orchestration import render_mp_formula, synthetic_rubackup_603_bundle

bundle = synthetic_rubackup_603_bundle()
formula_xp = render_mp_formula(bundle)

mp = bundle.target("mp_siem_28.0")
assert mp.rule is not None                 # taxonomy_agent MpSiemRule AST
assert mp.formula == formula_xp            # canonical formula.xp
assert mp.states.validation.state == "passed"
assert mp.states.replay.state == "pending"
assert mp.states.external.state == "unavailable"
```

`MpSiemBackend` deterministically lowers the existing RuBackup `SemanticRuleSpec`; it does not
load a second AST fixture. The typed `MpSiemRule` and canonical formula are embedded in
`MpSiemVariant`, preserve spec/evidence provenance and survive `RuleController.dumps()/loads()`.
The variant pins the full MP 28.0 taxonomy hash independently of the 28.0 syntax document set.
Non-RuBackup semantic shapes fail with catalogued `mp_unsupported_*` errors instead of approximate
lowering.

For another candidate, supply the full reference explicitly:

```python
from rule_orchestration import MpSiemBackend, RuleController, load_mp_siem_28_taxonomy

candidate = RuleController.create_bundle(spec)
run = MpSiemBackend.run(candidate, load_mp_siem_28_taxonomy())
formula_xp = run.formula
updated_bundle = run.bundle
```

MP validation executes only taxonomy field/Enum checks and AST → formula → AST round-trip. Native
validation/replay state is not changed by MP lowering. Static MP success does **not** prove MP
KEYVALUE/CSV/DateTime behavior, SDK/KB import, MP runtime replay or vendor coverage. MP replay
therefore remains `pending` and external acceptance remains `unavailable` until a real MP SIEM
environment is integrated. Отдельный `src/mp_siem_sdk/tmp/official_sdk_report.json` уже подтверждает
`rcc + normalizer-cli` replay той же формулы на 6/6 synthetic cases; этот внешний report не меняет
задекларированные состояния старого bundle adapter и не является MP import acceptance.

The synthetic corpus is explicitly non-vendor-confirmed. The byte-stable bundle golden is
`tests/fixtures/rubackup_603/v1.bundle.json`; MP renderer tests compare against the existing
`taxonomy_agent/tests/fixtures/rubackup_603_mp.rule` golden rather than duplicating it.

## External normalizer differential (opt-in)

`rule_orchestration.services.mp_acceptance.MpAcceptanceAdapter` is an isolated adapter for a real,
caller-supplied MP SDK installation. It requires all of the following: `normalizer-cli`, a prebuilt
`formulas_graph.json`, the KB path used for that graph, the directory containing `icudt55.dll` and
`icuuc55.dll`, the exact taxonomy pinned by the MP variant, and a finite positive timeout. Missing
inputs produce `state="acceptance_unavailable"`; they are not replaced by synthetic execution.
The adapter does not compile the graph or prove that the supplied graph, formula and KB correspond.

```python
from rule_orchestration.services.mp_acceptance import MpAcceptanceAdapter, MpAcceptanceEnvironment

run = MpAcceptanceAdapter().run(
    validated_bundle,
    MpAcceptanceEnvironment(
        normalizer_cli=r"C:\PTSIEMSDK\normalizer-cli.exe",
        formulas_graph=r"D:\mp-run\formulas_graph.json",
        knowledge_base=r"D:\mp-run\knowledgebase",
        sdk_library_dir=r"C:\PTSIEMSDK",
        taxonomy=load_mp_siem_28_taxonomy(),
        timeout_seconds=30,
    ),
)
```

Each positive and negative RAW case runs in a separate process with `--raw --mime=text/plain --stat
--not-norm=<temporary-file>`. One-case processes avoid assuming undocumented multi-event output
ordering or framing. Positive stdout must be exactly one strict JSON event object; after fields marked
`automatic` in the pinned taxonomy are removed, the remaining event must exactly equal the Native
replay target expectation. Negative acceptance requires documented `0/1/1` statistics, empty
normalized stdout and a non-empty not-normalized artifact. The adapter deliberately does not guess
the `--not-norm` schema. Arrays, ambiguous streams, duplicate JSON keys, malformed statistics and
unknown fields fail closed as `mp_acceptance_unsupported_output` or `mp_acceptance_invalid_output`.

A completed differential is **not** MP import acceptance. Even when all differential cases match,
this adapter leaves bundle external acceptance `unavailable`, reports `mp_import="not_run"`, and
leaves MP replay `pending`. Concrete process/comparison failures record `failed`; missing environment,
timeouts and unsupported/invalid output remain `acceptance_unavailable`. Temporary RAW/output files
are removed after every attempt. Unit tests inject fake runners and are not real MP execution,
import, differential or vendor-acceptance evidence. Real execution still requires the MP SDK runtime,
a graph actually built from the generated formula and matching KB/taxonomy, vendor-confirmed evidence,
and a separate real MP import acceptance check.

## Official artifact handoff

`run_agent_candidate(..., mp_artifact=..., mp_formula=..., mp_validation=...)` принимает один полный
официальный артефакт вместо повторного lowering. `MpSiemBackend.supply` проверяет formula/graph identity,
`ok=graph/replay` и покрытие всех evidence case ids, затем ставит MP validation/replay `passed` без второго
`rcc`. `MpSiemVariant.formula` может существовать без custom AST; `render_mp_formula` возвращает такую
формулу напрямую. Для следующего acceptance `MpAcceptanceEnvironment(formulas_graph_bytes=...)` безопасно
материализует graph bytes во временный `formulas_graph.json` и удаляет его после прогона.

## WP5a agent payload assembly

Три существующих агента могут передать package-local payloads как JSON-compatible mappings:

```python
from rule_orchestration import run_agent_candidate

run = run_agent_candidate(
    {"rule_id": "rubackup.603.pool_group_deleted", "description": "...", "extraction": extraction},
    {"rule_id": "rubackup.603.pool_group_deleted", "transformations": transformations},
    {"rule_id": "rubackup.603.pool_group_deleted", "event": event},
    evidence=evidence_corpus,
)

spec = run.spec
bundle = run.bundle
```

`assemble_agent_candidate()` валидирует эти формы в canonical `ExtractionGraph`, closed
`SemanticOperation` и `EventFacts`, требует совпадающие `rule_id` и явный nonempty evidence.
`run_agent_candidate()` затем выполняет MP lowering и Native replay. Существующие агенты не
импортируют этот пакет, а assembler не импортирует их services/loops. Это onboarding/reuse
контур, не clean-slate generation, full-corpus authoring или coordinated publication.

## Coordinated Workflow и live smoke

Последовательный вход новых RAW/corpus для supported combined authoring вынесен в
`src/coordinated_workflow`. Этот пакет вызывает трёх агентов и затем `run_agent_candidate()`;
`rule_orchestration` остаётся детерминированной библиотекой и не импортирует workflow.

```powershell
cd src/coordinated_workflow
uv run coordinated-workflow path/to/request.json --output-dir tmp/workflow
uv run python tmp\smoke_rubackup_agent_payloads.py
```

Smoke использует изолированную `parser_test` и отдельную SQLite taxonomy, реальные embeddings и
три traces. Подтверждённая граница: RuBackup onboarding/reuse, Native replay **6/6**, MP validation
`passed`, MP replay `pending`, external `unavailable`. Это не clean-slate generation, coordinated
publication или MP import acceptance. Production runner не сбрасывает схемы и не выбирает latest
case; все случайные/development материализаторы живут только в `tmp/` нового workflow.

## Checks

```powershell
uv sync
just test          # ruff + import-linter + domain docs + errors + pyright + pytest
just test-fast     # pytest only
```
