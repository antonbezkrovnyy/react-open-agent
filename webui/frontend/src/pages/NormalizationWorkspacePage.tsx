import { Fragment, useEffect, useState } from "react";
import { CheckCircle2, FileCheck2, GitBranch, Play, Save, Send, ShieldCheck, WandSparkles } from "lucide-react";
import { get, useApi } from "../api";
import type { NormalizationDiff, NormalizationDraft, NormalizationParserDetail, NormalizationPreview, NormalizationWork, ParserItem } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel } from "../ui";

const emptyWork: NormalizationWork = { normalization_fields: [], value_sets: [], lookups: [], transforms: [], normalization_components: [], normalization_profiles: [] };

type DraftDetail = { snapshot: NormalizationWork & { version?: number } };
type SuggestResult = { ok: boolean; text?: string; error?: string; work?: NormalizationWork; preview?: NormalizationPreview; validation?: Record<string, unknown>; model_metrics?: { model_calls?: number; total_tokens?: number } };

function workFromSnapshot(snapshot: NormalizationWork): NormalizationWork {
  return {
    normalization_fields: snapshot.normalization_fields ?? [],
    value_sets: snapshot.value_sets ?? [],
    lookups: snapshot.lookups ?? [],
    transforms: snapshot.transforms ?? [],
    normalization_components: snapshot.normalization_components ?? [],
    normalization_profiles: snapshot.normalization_profiles ?? [],
  };
}

export default function NormalizationWorkspacePage({ parserId, draftIdentifier, onChanged = () => {} }: { parserId?: string; draftIdentifier?: string; onChanged?: () => void }) {
  const parsers = useApi<{ items: ParserItem[] }>("/api/parsers");
  const drafts = useApi<{ items: NormalizationDraft[] }>("/api/normalization/drafts");
  const [selectedParser, setSelectedParser] = useState(parserId ?? "");
  const [detail, setDetail] = useState<NormalizationParserDetail | null>(null);
  const [workText, setWorkText] = useState(JSON.stringify(emptyWork, null, 2));
  const [raw, setRaw] = useState("");
  const [contextText, setContextText] = useState("{}");
  const [preview, setPreview] = useState<NormalizationPreview | null>(null);
  const [message, setMessage] = useState("Проверь существующие definitions, улучши typed normalization и сохрани полный provenance.");
  const [suggestion, setSuggestion] = useState<SuggestResult | null>(null);
  const [currentDraft, setCurrentDraft] = useState<string | null>(draftIdentifier ?? null);
  const [diff, setDiff] = useState<NormalizationDiff | null>(null);
  const [validation, setValidation] = useState<Record<string, unknown> | null>(null);
  const [publication, setPublication] = useState<Record<string, unknown> | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedParser && parsers.data?.items.length) setSelectedParser(parserId ?? parsers.data.items[0].parser_id);
  }, [parsers.data, parserId, selectedParser]);

  useEffect(() => {
    if (!selectedParser) return;
    let active = true;
    setBusy("load");
    setError(null);
    setPreview(null);
    setSuggestion(null);
    setValidation(null);
    setPublication(null);
    setDiff(null);
    Promise.all([
      get<NormalizationParserDetail>(`/api/normalization/parsers/${encodeURIComponent(selectedParser)}`),
      draftIdentifier ? get<DraftDetail>(`/api/normalization/drafts/${encodeURIComponent(draftIdentifier)}`) : Promise.resolve(null),
    ]).then(([parser, draft]) => {
      if (!active) return;
      setDetail(parser);
      const work = workFromSnapshot(draft?.snapshot ?? parser.normalization ?? emptyWork);
      setWorkText(JSON.stringify(work, null, 2));
      const firstEvidence = parser.parser.evidence?.[0];
      setRaw(firstEvidence?.raw ?? parser.parser.example ?? "");
      setContextText(JSON.stringify(firstEvidence?.context ?? {}, null, 2));
      setCurrentDraft(draftIdentifier ?? null);
    }).catch((reason) => {
      if (active) setError(reason instanceof Error ? reason.message : String(reason));
    }).finally(() => {
      if (active) setBusy("");
    });
    return () => { active = false; };
  }, [selectedParser, draftIdentifier]);

  function parseWork(): NormalizationWork {
    const parsed = JSON.parse(workText) as NormalizationWork;
    return workFromSnapshot(parsed);
  }

  function parseContext(): Record<string, unknown> {
    const parsed = JSON.parse(contextText) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("Normalization context должен быть JSON object");
    return parsed as Record<string, unknown>;
  }

  async function runPreview() {
    setBusy("preview");
    setError(null);
    try {
      const result = await get<NormalizationPreview>("/api/normalization/preview", { method: "POST", body: JSON.stringify({ ...parseWork(), raw, parser_id: selectedParser, context: parseContext() }) });
      setPreview(result);
      return result;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      return null;
    } finally { setBusy(""); }
  }

  async function suggest() {
    setBusy("suggest");
    setError(null);
    try {
      const result = await get<SuggestResult>("/api/normalization/suggest", { method: "POST", body: JSON.stringify({ message, raw, parser_id: selectedParser, work: parseWork(), context: parseContext() }) });
      setSuggestion(result);
      if (!result.ok) throw new Error(result.error || "Normalization agent завершился с ошибкой");
      if (result.work) setWorkText(JSON.stringify(workFromSnapshot(result.work), null, 2));
      if (result.preview) setPreview(result.preview);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(""); }
  }

  async function loadDiff(draftId: string) {
    setDiff(await get<NormalizationDiff>(`/api/normalization/drafts/${encodeURIComponent(draftId)}/diff`));
  }

  async function saveDraft() {
    setBusy("save");
    setError(null);
    setPublication(null);
    try {
      const result = await get<{ ok: boolean; error?: string; draft_id?: string }>("/api/normalization/drafts", { method: "POST", body: JSON.stringify(parseWork()) });
      if (!result.ok || !result.draft_id) throw new Error(result.error || "Draft не создан");
      setCurrentDraft(result.draft_id);
      await loadDiff(result.draft_id);
      drafts.reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(""); }
  }

  async function validateDraft() {
    if (!currentDraft) return;
    setBusy("validate");
    setError(null);
    try {
      setValidation(await get<Record<string, unknown>>(`/api/normalization/drafts/${encodeURIComponent(currentDraft)}/validate`, { method: "POST" }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(""); }
  }

  async function publishDraft() {
    if (!currentDraft || !window.confirm("Опубликовать новый Normalization release? Parser Registry и grammar не изменятся.")) return;
    setBusy("publish");
    setError(null);
    try {
      const result = await get<Record<string, unknown> & { ok?: boolean; error?: string }>(`/api/normalization/drafts/${encodeURIComponent(currentDraft)}/publish`, { method: "POST" });
      setPublication(result);
      if (!result.ok) throw new Error(result.error || "Публикация не выполнена");
      drafts.reload();
      onChanged();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(""); }
  }

  async function openDraft(draft: NormalizationDraft) {
    const parser = draft.parser_ids[0];
    if (!parser) return;
    window.location.hash = `normalization-draft/${encodeURIComponent(draft.draft_id)}/${encodeURIComponent(parser)}`;
  }

  return <>
    <PageHeader eyebrow="NORMALIZATION WORKSPACE" title="Семантический mapping" description="Parser grammar остаётся read-only. Редактируются только typed Normalization definitions, profiles, Evidence и lineage." actions={<Badge tone="violet"><GitBranch size={14} /> Parser R{detail?.parser_release ?? "…"} · Normalization R{detail?.normalization_release ?? "…"}</Badge>} />
    <Panel className="filters-panel"><div className="filters-row"><label className="select-label">Parser<select value={selectedParser} onChange={(event) => { window.location.hash = `normalization/${encodeURIComponent(event.target.value)}`; }}><option value="">Выберите parser</option>{parsers.data?.items.map((parser) => <option key={parser.parser_id} value={parser.parser_id}>{parser.parser_id}</option>)}</select></label><Badge tone="info">{detail?.output_contract.schema_version ?? "schema pin"}</Badge>{currentDraft && <Badge tone="violet">Draft {currentDraft.slice(0, 10)}…</Badge>}</div></Panel>
    {parsers.loading && <Loading />}
    {parsers.error && <ErrorState message={parsers.error} retry={parsers.reload} />}
    {!parsers.loading && !parsers.data?.items.length && <Empty>Parser Registry не содержит опубликованных parsers</Empty>}
    {busy === "load" && <Loading label="Загружаем Parser contract и Normalization work…" />}
    {error && <div className="error-summary" role="alert">{error}</div>}
    {detail && <div className="normalization-layout">
      <div className="normalization-main">
        <Panel className="normalization-panel">
          <div className="section-heading"><div><h2>Evidence и explicit context</h2><p>Если год отсутствует, используется текущий; без timezone применяется Europe/Moscow. Явно переданный context имеет приоритет.</p></div><Badge tone="info">{selectedParser}</Badge></div>
          {!!detail.parser.evidence?.length && <div className="chip-list normalization-evidence-list">{detail.parser.evidence.map((item, index) => <button key={index} className={raw === item.raw ? "chip chip-active" : "chip"} onClick={() => { setRaw(item.raw); setContextText(JSON.stringify(item.context ?? {}, null, 2)); }}>Evidence {index + 1}</button>)}</div>}
          <div className="form-grid normalization-input-grid"><label className="form-field form-field-wide">RAW через Parser<input className="code-input" value={raw} onChange={(event) => setRaw(event.target.value)} /></label><label className="form-field form-field-wide">NormalizationContext JSON<textarea className="code-input" rows={5} value={contextText} onChange={(event) => setContextText(event.target.value)} /></label></div>
          <div className="editor-actions"><button className="button button-primary" disabled={busy !== "" || !selectedParser || !raw} onClick={() => void runPreview()}><Play size={15} /> {busy === "preview" ? "Проверяем…" : "Preview normalization"}</button></div>
        </Panel>
        <Panel>
          <div className="section-heading"><div><h2>Typed Normalization work</h2><p>Fields, ValueSet, Lookup, Transform, Components и один scoped Profile. `$raw` и Parser internals запрещены схемой.</p></div><FileCheck2 size={20} /></div>
          <label className="form-field">Work JSON<textarea className="code-input normalization-work-input" rows={28} value={workText} onChange={(event) => { setWorkText(event.target.value); setDiff(null); setValidation(null); }} spellCheck={false} /></label>
          <div className="editor-actions normalization-save-actions"><button className="button button-primary" disabled={busy !== "" || !selectedParser} onClick={() => void saveDraft()}><Save size={15} /> {busy === "save" ? "Сохраняем…" : "Сохранить Normalization draft"}</button></div>
        </Panel>
        <Panel>
          <div className="section-heading"><div><h2>Normalization agent</h2><p>Модель получает только read/search/local upsert tools. Save и publish выполняет контроллер после independent validation.</p></div><WandSparkles size={20} /></div>
          <label className="form-field">Задача<textarea rows={3} value={message} onChange={(event) => setMessage(event.target.value)} /></label>
          <div className="editor-actions"><button className="button button-secondary" disabled={busy !== "" || !selectedParser || !raw} onClick={() => void suggest()}><Send size={15} /> {busy === "suggest" ? "Agent работает…" : "Предложить изменение"}</button></div>
          {suggestion && <div className="advisor-message advisor-message-advisor"><strong>{suggestion.ok ? "Проверенное предложение" : "Agent blocked"}</strong><p>{suggestion.text || suggestion.error}</p>{suggestion.model_metrics && <small>{suggestion.model_metrics.model_calls ?? 0} calls · {suggestion.model_metrics.total_tokens ?? 0} tokens</small>}</div>}
        </Panel>
      </div>
      <aside className="normalization-side">
        <Panel>
          <div className="section-heading"><div><h2>Draft lifecycle</h2><p>Save → diff → validate → publish</p></div><ShieldCheck size={20} /></div>
          {!currentDraft && <Empty>Сначала сохраните проверенный work</Empty>}
          {currentDraft && <><p className="mono description">{currentDraft}</p><div className="editor-actions"><button className="button button-secondary" disabled={busy !== ""} onClick={() => void loadDiff(currentDraft)}>Diff</button><button className="button button-secondary" disabled={busy !== ""} onClick={() => void validateDraft()}><CheckCircle2 size={14} /> {busy === "validate" ? "Проверяем…" : "Validate"}</button><button className="button button-primary" disabled={busy !== ""} onClick={() => void publishDraft()}>Publish</button></div></>}
          {diff && <details className="advanced-json" open><summary>Diff · +{diff.counts.added ?? 0} ~{diff.counts.changed ?? 0} −{diff.counts.removed ?? 0}</summary><CodeBlock>{JSON.stringify(diff.entries, null, 2)}</CodeBlock></details>}
          {validation && <div className="validation-result"><Badge tone={validation.ok ? "success" : "danger"}>{validation.ok ? "Validation passed" : "Validation failed"}</Badge><CodeBlock>{JSON.stringify(validation, null, 2)}</CodeBlock></div>}
          {publication && <div className="publish-result"><Badge tone={publication.ok ? "success" : "danger"}>{String(publication.status ?? "publication")}</Badge><CodeBlock>{JSON.stringify(publication, null, 2)}</CodeBlock></div>}
        </Panel>
        <Panel><div className="section-heading"><div><h2>Активные drafts</h2><p>Открытие восстанавливает полный snapshot</p></div><Badge tone="info">{drafts.data?.items.length ?? 0}</Badge></div><div className="draft-list">{drafts.data?.items.map((draft) => <button className={currentDraft === draft.draft_id ? "draft-item draft-item-active" : "draft-item"} key={draft.draft_id} onClick={() => void openDraft(draft)}><strong className="mono">{draft.parser_ids.join(", ") || draft.draft_id.slice(0, 12)}</strong><span>base R{draft.base_release} · Parser R{draft.parser_release}</span></button>)}</div></Panel>
        <Panel><div className="section-heading"><div><h2>Parser output contract</h2><p>Только captures и типы; grammar не редактируется</p></div></div><CodeBlock>{JSON.stringify(detail.output_contract, null, 2)}</CodeBlock></Panel>
      </aside>
    </div>}
    {preview && detail && <NormalizationResult preview={preview} parser={detail.parser} />}
  </>;
}

function displayValue(value: unknown): string {
  if (value === undefined) return "—";
  return typeof value === "string" ? value : JSON.stringify(value) ?? "—";
}

function NormalizationResult({ preview, parser }: { preview: NormalizationPreview; parser: NormalizationParserDetail["parser"] }) {
  const [selected, setSelected] = useState<string | null>(null);
  return <Panel className="normalization-panel">
    <div className="section-heading"><div><h2>Результат preview</h2><p>State hash {preview.state_hash}</p></div><Badge tone={preview.ok ? "success" : "danger"}>{preview.ok ? "passed" : "failed"}</Badge></div>
    {!!preview.errors.length && <div className="error-summary">{preview.errors.join("\n")}</div>}
    <div className="table-scroll"><table className="schema-table normalization-preview-table"><thead><tr><th>Поле</th><th>Значение</th><th>Исходное значение</th><th>Исходный тип</th><th>Конечный тип</th><th>Описание</th></tr></thead><tbody>{Object.entries(preview.normalized).map(([name, value]) => {
      const field = preview.fields[name];
      const lineage = preview.lineage.find((item) => item.field === name);
      const source = lineage ? Object.values(lineage.source_values).map(displayValue).join(", ") : "—";
      const expanded = selected === name;
      return <Fragment key={name}><tr className={expanded ? "selected-row clickable-row" : "clickable-row"} onClick={() => setSelected(expanded ? null : name)} aria-expanded={expanded}><td><strong className="mono">{name}</strong><Badge tone="violet">{field?.type ?? lineage?.output_type ?? typeof value}</Badge></td><td className="normalization-value-cell mono">{displayValue(value)}</td><td className="normalization-source-cell mono">{source}</td><td><Badge tone="neutral">{lineage?.input_type ?? "—"}</Badge></td><td><Badge tone="violet">{field?.type ?? lineage?.output_type ?? typeof value}</Badge></td><td className="description-cell">{field?.description || "—"}</td></tr>{expanded && <tr className="expanded-row"><td colSpan={6}><div className="normalization-row-detail">{lineage ? <dl className="normalization-lineage"><div><dt>Rule</dt><dd className="mono">{lineage.rule}</dd></div><div><dt>Sources</dt><dd className="mono">{JSON.stringify(lineage.source_values)}</dd></div><div><dt>Types</dt><dd>{lineage.input_type} → {lineage.output_type}</dd></div>{lineage.transform && <div><dt>Transform</dt><dd className="mono">{lineage.transform}</dd></div>}{lineage.lookup && <div><dt>Lookup</dt><dd className="mono">{lineage.lookup}</dd></div>}{lineage.component && <div><dt>Component</dt><dd className="mono">{lineage.component} / {lineage.component_instance}</dd></div>}</dl> : <Empty>Для этого поля нет lineage</Empty>}</div></td></tr>}</Fragment>;
    })}</tbody></table></div>
    {!!Object.keys(preview.unused_captures).length && <section className="unused-captures-section"><h3>Unused captures</h3><p className="description">Эти значения доказаны Parser, но активный NormalizationProfile не назначает им отдельное normalized-поле.</p><div className="unused-captures-list">{Object.entries(preview.unused_captures).map(([name, value]) => { const parserField = parser.record_schema.find((field) => field.name === name || field.source === `$.${name}`); return <article className="unused-capture-item" key={name}><div className="editor-actions"><strong className="mono">{name}</strong><Badge tone="neutral">{parserField?.type ?? typeof value}</Badge><code>{displayValue(value)}</code></div><p>{parserField?.description || "Parser не предоставил дополнительное описание."}</p><small>В активном NormalizationProfile нет правила нормализации для этого capture. Значение остаётся доступным в Parser output и Evidence.</small></article>; })}</div></section>}
    <details className="advanced-json"><summary>Captures JSON</summary><CodeBlock>{JSON.stringify(preview.captures, null, 2)}</CodeBlock></details>
  </Panel>;
}
