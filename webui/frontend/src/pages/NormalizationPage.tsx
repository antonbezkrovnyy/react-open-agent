import { useEffect, useState } from "react";
import { Save, Send, ShieldCheck } from "lucide-react";
import { get, useApi } from "../api";
import NormalizationPanel from "./NormalizationPanel";
import type { DiffResult, NormalizationPreview, NormalizationWork, ParserItem, PublishResult, ValidationResult } from "../types";
import { Badge, Empty, ErrorState, Loading, PageHeader, Panel } from "../ui";

type ParserSource = {
  parser: ParserItem;
  parser_release: number;
  normalization_release: number;
  normalization: NormalizationWork;
  output_contract: {
    schema_version: string;
    evidence: number;
    outcomes: string[];
    fields: { name: string; type: string; required: boolean; nullable: boolean; coverage: number }[];
  };
};

type NormalizationDraft = {
  draft_id: string;
  parser_release: number;
  snapshot: NormalizationWork & { normalization_profiles: { parser_id: string }[] };
};

const emptyWork: NormalizationWork = {
  normalization_fields: [],
  value_sets: [],
  lookups: [],
  transforms: [],
  normalization_components: [],
  normalization_profiles: [],
};

export default function NormalizationPage({ parserId, draftIdentifier, draftParserId, onPublished }: {
  parserId?: string;
  draftIdentifier?: string;
  draftParserId?: string;
  onPublished?: () => void;
}) {
  const parsers = useApi<{ items: ParserItem[] }>("/api/parsers");
  const [source, setSource] = useState<ParserSource | null>(null);
  const [raw, setRaw] = useState("");
  const [work, setWork] = useState<NormalizationWork>(emptyWork);
  const [preview, setPreview] = useState<NormalizationPreview | null>(null);
  const [draftId, setDraftId] = useState<string | null>(draftIdentifier ?? null);
  const [diff, setDiff] = useState<DiffResult | null>(null);
  const [validation, setValidation] = useState<ValidationResult | null>(null);
  const [published, setPublished] = useState<PublishResult | null>(null);
  const [savedWorkKey, setSavedWorkKey] = useState("");
  const [validatedWorkKey, setValidatedWorkKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const workKey = JSON.stringify(work);

  useEffect(() => {
    let current = true;
    setBusy(true);
    setError(null);
    const request = draftIdentifier
      ? get<NormalizationDraft>(`/api/normalization/drafts/${draftIdentifier}`).then((draft) => {
        const selectedParserId = draftParserId ?? draft.snapshot.normalization_profiles[0]?.parser_id;
        if (!selectedParserId) throw new Error("В normalization draft нет parser_id");
        return get<ParserSource>(`/api/normalization/parsers/${selectedParserId}`).then((parserSource) => ({ parserSource, draft }));
      })
      : parserId
        ? get<ParserSource>(`/api/normalization/parsers/${parserId}`).then((parserSource) => ({ parserSource, draft: null }))
        : Promise.resolve(null);
    request.then((loaded) => {
      if (!current || !loaded) return;
      const { parserSource, draft } = loaded;
      setSource(parserSource);
      setRaw(parserSource.parser.evidence[0]?.raw ?? "");
      setWork(draft?.snapshot ?? parserSource.normalization);
      setDraftId(draft?.draft_id ?? null);
      setSavedWorkKey(draft ? JSON.stringify(draft.snapshot) : "");
      setValidatedWorkKey("");
      setPreview(null);
      setDiff(null);
      setValidation(null);
      setPublished(null);
    }).catch((reason) => {
      if (current) setError(reason instanceof Error ? reason.message : String(reason));
    }).finally(() => {
      if (current) setBusy(false);
    });
    return () => { current = false; };
  }, [parserId, draftIdentifier, draftParserId]);

  function selectParser(value: string) {
    window.location.hash = value ? `normalization/${encodeURIComponent(value)}` : "normalization";
  }

  async function loadDiff(identifier: string) {
    setDiff(await get<DiffResult>(`/api/normalization/drafts/${identifier}/diff`));
  }

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const result = await get<{ ok: boolean; error?: string; draft_id: string }>("/api/normalization/drafts", {
        method: "POST",
        body: JSON.stringify(work),
      });
      if (!result.ok) throw new Error(result.error || "Normalization draft не сохранён");
      setDraftId(result.draft_id);
      setSavedWorkKey(workKey);
      setValidatedWorkKey("");
      await loadDiff(result.draft_id);
      window.location.hash = `normalization/draft/${encodeURIComponent(result.draft_id)}/${encodeURIComponent(source?.parser.parser_id ?? "")}`;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function validate() {
    if (!draftId) return;
    setBusy(true);
    setError(null);
    try {
      const result = await get<ValidationResult>(`/api/normalization/drafts/${draftId}/validate`, { method: "POST" });
      setValidation(result);
      setValidatedWorkKey(result.ok ? workKey : "");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function publish() {
    if (!draftId) return;
    setBusy(true);
    setError(null);
    try {
      const result = await get<PublishResult>(`/api/normalization/drafts/${draftId}/publish`, { method: "POST" });
      setPublished(result);
      if (result.ok) onPublished?.();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  const hasUnsavedChanges = Boolean(draftId && savedWorkKey !== workKey);
  const canPublish = Boolean(draftId && savedWorkKey === workKey && validatedWorkKey === workKey && preview?.ok);
  const profile = source?.normalization.normalization_profiles.find((item) => item.parser_id === source.parser.parser_id) as { parser_schema_version?: string } | undefined;
  const schemaPinned = Boolean(profile?.parser_schema_version && profile.parser_schema_version === source?.output_contract.schema_version);
  return <>
    <PageHeader
      eyebrow="NORMALIZATION REGISTRY"
      title="Нормализация"
      description="Отдельный Registry поверх готового parser release. Parser здесь доступен только для чтения captures и Evidence; grammar редактируется в другом workspace."
      actions={source && <div className="summary-badges"><Badge tone="info">parser release {source.parser_release}</Badge><Badge tone="violet">normalization release {source.normalization_release}</Badge><Badge tone={schemaPinned ? "success" : "danger"}>{schemaPinned ? `schema ${source.output_contract.schema_version.slice(0, 12)}` : "schema pin требует validation"}</Badge></div>}
    />
    {error && <div className="error-summary" role="alert">{error}</div>}
    <Panel className="filters-panel"><div className="filters-row"><label className="select-label">Parser source<select value={parserId ?? source?.parser.parser_id ?? ""} onChange={(event) => selectParser(event.target.value)}><option value="">Выберите parser</option>{parsers.data?.items.map((item) => <option key={item.parser_id} value={item.parser_id}>{item.parser_id}</option>)}</select></label>{draftId && <Badge tone="neutral">draft {draftId.slice(0, 12)}</Badge>}</div></Panel>
    {(busy || parsers.loading) && <Loading label="Загружаем независимые Registry…" />}
    {parsers.error && <ErrorState message={parsers.error} retry={parsers.reload} />}
    {!source && !busy && <Panel><Empty>Выберите готовый parser для нормализации</Empty></Panel>}
    {source && <>
      <Panel>
        <div className="section-heading"><div><h2>Parser source · read-only</h2><p>{source.parser.description}</p></div><Badge tone="info">{source.parser.parser_id}</Badge></div>
        <div className="form-grid">
          <label className="form-field">Evidence preset<select value={raw} onChange={(event) => setRaw(event.target.value)}>{source.parser.evidence.map((item, index) => <option key={index} value={item.raw}>{item.raw}</option>)}</select></label>
          <label className="form-field form-field-wide">RAW для normalization preview<textarea className="code-input" rows={4} value={raw} onChange={(event) => setRaw(event.target.value)} /></label>
        </div>
        <details className="output-contract"><summary>Versioned output contract · {source.output_contract.fields.length} полей</summary><p className="description">Schema <span className="mono">{source.output_contract.schema_version.slice(0, 16)}</span> · Evidence {source.output_contract.evidence} · outcomes {source.output_contract.outcomes.join("/")}</p><div className="table-scroll"><table className="schema-table"><thead><tr><th>Поле</th><th>Тип</th><th>Required</th><th>Nullable</th><th>Coverage</th></tr></thead><tbody>{source.output_contract.fields.map((field) => <tr key={field.name}><td className="mono">{field.name}</td><td>{field.type}</td><td>{String(field.required)}</td><td>{String(field.nullable)}</td><td>{Math.round(field.coverage * 100)}%</td></tr>)}</tbody></table></div></details>
      </Panel>
      <NormalizationPanel parserId={source.parser.parser_id} raw={raw} work={work} onWork={(next) => { setWork(next); setValidatedWorkKey(""); }} onPreview={setPreview} />
      <Panel>
        <div className="section-heading"><div><h2>Normalization draft lifecycle</h2><p>Только Normalization Registry; parser drafts и releases не изменяются</p></div></div>
        <div className="editor-actions"><button className="button button-primary" disabled={busy || !work.normalization_profiles.length} onClick={save}><Save size={15} /> Сохранить normalization draft</button><button className="button button-secondary" disabled={busy || !draftId || hasUnsavedChanges} onClick={validate}><ShieldCheck size={15} /> Validate</button><button className="button button-primary" disabled={busy || !canPublish} onClick={publish}><Send size={15} /> Опубликовать normalization release</button></div>
        {hasUnsavedChanges && <p className="description publish-hint">Есть несохранённые изменения normalization work. Сохраните новый draft перед повторной validation.</p>}
        {validation && <div className="validation-result"><h3>Validation <Badge tone={validation.ok ? "success" : "danger"}>{validation.ok ? "ОК" : "Ошибка"}</Badge></h3>{!!validation.issues.length && <ul>{validation.issues.map((issue, index) => <li key={index}>{issue.kind}: {issue.error}</li>)}</ul>}</div>}
        {published && <div className="publish-result"><Badge tone={published.ok ? "success" : "danger"}>{published.ok ? `Normalization release ${published.version}` : published.error}</Badge></div>}
      </Panel>
      {!!diff?.entries.length && <Panel><div className="section-heading"><div><h2>Normalization diff</h2><p>Parser definitions отсутствуют в этом diff</p></div></div><div className="changes-list">{diff.entries.map((entry) => <div className="change-row" key={`${entry.kind}-${entry.name}`}><Badge tone={entry.status === "added" ? "success" : entry.status === "removed" ? "danger" : "info"}>{entry.status}</Badge><span>{entry.kind}</span><strong className="mono">{entry.name}</strong></div>)}</div></Panel>}
    </>}
  </>;
}
