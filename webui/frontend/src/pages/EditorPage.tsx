import { useEffect, useRef, useState } from "react";
import { FilePlus2, Play, Save, Send, ShieldCheck } from "lucide-react";
import { get, useApi } from "../api";
import ComponentEditor from "./ComponentEditor";
import type { DiffResult, DraftSummary, ExecuteResult, ParserItem, PublishResult, ValidationResult } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel } from "../ui";

const template = {
  parser_id: "custom.event",
  family: "custom",
  description: "Пользовательский parser для одного слова",
  raw: "denied",
  required: "value",
  components: {
    literals: [],
    atoms: [{
      name: "WORD",
      pattern: "\\S+",
      description: "Одно непробельное слово",
      positive_examples: ["denied"],
      negative_examples: ["two words"],
    }],
    composites: [{
      name: "WORD_EVENT",
      syntax: "grok",
      pattern: "%{WORD:value}",
      description: "Capture одного слова",
      positive_examples: ["denied"],
      negative_examples: ["two words"],
    }],
  },
  layers: [{ id: "root", source: "$raw", kind: "grok", mode: "fullmatch", composite: "WORD_EVENT", codec: null, params: {} }],
  expected: { value: "denied" },
};

function pretty(value: unknown) {
  return JSON.stringify(value, null, 2);
}

const diffStatusLabels = {
  added: "Добавлено",
  removed: "Удалено",
  changed: "Изменено",
};

const draftStatusLabels: Record<string, string> = {
  draft: "черновик",
  published: "опубликовано",
  stale: "устаревший",
  rejected: "отклонён",
};

function sourceSchema(required: string) {
  return required.split(",").map((name) => name.trim()).filter(Boolean).map((name) => ({
    name,
    source: `$.${name}`,
    required: true,
    category: "dynamic",
    type: "string",
    role: "terminal",
    description: name.replaceAll("_", " "),
    value: null,
    confidence: "observed",
    sources: [],
    allowed_when: {},
    required_when: {},
  }));
}

export default function EditorPage({ parserId, initialRaw }: { parserId?: string; initialRaw?: string }) {
  const [id, setId] = useState(template.parser_id);
  const [family, setFamily] = useState(template.family);
  const [description, setDescription] = useState(template.description);
  const [raw, setRaw] = useState(template.raw);
  const [required, setRequired] = useState(template.required);
  const [components, setComponents] = useState(pretty(template.components));
  const [layers, setLayers] = useState(pretty(template.layers));
  const [schema, setSchema] = useState(pretty(sourceSchema(template.required)));
  const [expected, setExpected] = useState(pretty(template.expected));
  const [negative, setNegative] = useState("two words");
  const [draftId, setDraftId] = useState<string | null>(null);
  const [diff, setDiff] = useState<DiffResult | null>(null);
  const [componentValidation, setComponentValidation] = useState<ValidationResult | null>(null);
  const [releaseValidation, setReleaseValidation] = useState<ValidationResult | null>(null);
  const [execution, setExecution] = useState<ExecuteResult | null>(null);
  const [published, setPublished] = useState<PublishResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [draftNonce, setDraftNonce] = useState(0);
  const errorRef = useRef<HTMLDivElement>(null);
  const drafts = useApi<{ items: DraftSummary[] }>(`/api/drafts?nonce=${draftNonce}`);

  useEffect(() => {
    if (!parserId) return;
    get<ParserItem & { components: { kind: string }[] }>(`/api/parsers/${parserId}`)
      .then((parser) => {
        setId(parser.parser_id);
        setFamily(parser.family);
        setDescription(parser.description);
        setRaw(parser.example ?? "");
        setRequired(parser.required_fields.join(", "));
        setComponents(pretty({
          literals: parser.components.filter((item) => item.kind === "literal"),
          atoms: parser.components.filter((item) => item.kind === "atom"),
          composites: parser.components.filter((item) => item.kind === "composite"),
        }));
        setLayers(pretty(parser.layers));
        setSchema(pretty(parser.record_schema));
        setExpected(pretty(parser.evidence[0]?.expected ?? {}));
        setNegative(parser.negative_evidence.join("\n"));
        setDraftId(null);
        setDiff(null);
        setPublished(null);
      })
      .catch((reason) => setError(reason instanceof Error ? reason.message : String(reason)));
  }, [parserId]);

  useEffect(() => {
    if (initialRaw !== undefined) setRaw(initialRaw);
  }, [initialRaw]);

  useEffect(() => {
    if (error) errorRef.current?.focus();
  }, [error]);

  function payload() {
    const parsedComponents = JSON.parse(components);
    const parsedLayers = JSON.parse(layers);
    const parsedSchema = JSON.parse(schema);
    const parsedExpected = JSON.parse(expected);
    return {
      ...parsedComponents,
      parsers: [{
        parser_id: id,
        family,
        layers: parsedLayers,
        applicability: [],
        required_fields: required.split(",").map((name) => name.trim()).filter(Boolean),
        record_schema: parsedSchema,
        evidence: [{ raw, expected: parsedExpected }],
        negative_evidence: negative.split("\n").map((item) => item.trim()).filter(Boolean),
        description,
      }],
      family_descriptions: { [family]: description },
    };
  }

  async function loadDiff(identifier: string) {
    const result = await get<DiffResult>(`/api/drafts/${identifier}/diff`);
    setDiff(result);
  }

  async function save() {
    setBusy(true);
    setError(null);
    setPublished(null);
    try {
      const body = payload();
      const result = await get<{ ok: boolean; error?: string; draft_id: string; base_release: number }>(
        draftId ? `/api/drafts/${draftId}` : "/api/drafts",
        { method: draftId ? "PUT" : "POST", body: JSON.stringify(body) },
      );
      if (!result.ok) throw new Error(result.error || "Не удалось сохранить draft");
      setDraftId(result.draft_id);
      setComponentValidation(null);
      setReleaseValidation(null);
      setExecution(null);
      await loadDiff(result.draft_id);
      setDraftNonce((value) => value + 1);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function validate(scope: "components" | "release") {
    if (!draftId) return;
    setBusy(true);
    setError(null);
    try {
      const result = await get<ValidationResult>(`/api/drafts/${draftId}/validate?scope=${scope}`, { method: "POST" });
      if (scope === "components") setComponentValidation(result);
      else setReleaseValidation(result);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function execute() {
    if (!draftId) return;
    setBusy(true);
    setError(null);
    try {
      setExecution(await get<ExecuteResult>(`/api/drafts/${draftId}/execute`, {
        method: "POST",
        body: JSON.stringify({ raw, parser_id: id }),
      }));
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
      setPublished(await get<PublishResult>(`/api/drafts/${draftId}/publish`, { method: "POST" }));
      setDraftNonce((value) => value + 1);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function openDraft(identifier: string) {
    setError(null);
    try {
      const draft = await get<{ snapshot: { parsers: ParserItem[]; literals: unknown[]; atoms: unknown[]; composites: unknown[] } }>(`/api/drafts/${identifier}`);
      const parser = draft.snapshot.parsers[0];
      if (!parser) throw new Error("В draft нет ParserDefinition");
      setId(parser.parser_id);
      setFamily(parser.family);
      setDescription(parser.description);
      setRaw(parser.evidence[0]?.raw ?? "");
      setRequired(parser.required_fields.join(", "));
      setComponents(pretty({
        literals: draft.snapshot.literals,
        atoms: draft.snapshot.atoms,
        composites: draft.snapshot.composites,
      }));
      setLayers(pretty(parser.layers));
      setSchema(pretty(parser.record_schema));
      setExpected(pretty(parser.evidence[0]?.expected ?? {}));
      setNegative(parser.negative_evidence.join("\n"));
      setDraftId(identifier);
      setPublished(null);
      await loadDiff(identifier);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  return (
    <>
      <PageHeader
        eyebrow="РЕДАКТОР РЕЕСТРА"
        title={parserId ? "Редактирование парсера" : "Новый парсер"}
        description="Исходная строка остаётся неизменной. Меняются только определение парсера и компоненты: черновик → изменения → проверка → выполнение → публикация."
        actions={<Badge tone={draftId ? "info" : "neutral"}>{draftId ? `черновик ${draftId.slice(0, 10)}…` : "черновик ещё не создан"}</Badge>}
      />
      <div className="editor-layout">
        <div className="editor-main">
          {error && <div className="error-summary" role="alert" tabIndex={-1} ref={errorRef}><strong>Не удалось выполнить операцию</strong><p>{error}</p></div>}
          <Panel>
            <div className="section-heading"><div><h2>1. Определение парсера и примеры</h2><p>Данные формы сохраняются при любой ошибке</p></div></div>
            <div className="form-grid">
              <label className="form-field" htmlFor="parser-id">Идентификатор парсера<input id="parser-id" value={id} onChange={(event) => setId(event.target.value)} /></label>
              <label className="form-field" htmlFor="parser-family">Семейство<input id="parser-family" value={family} onChange={(event) => setFamily(event.target.value)} /></label>
              <label className="form-field form-field-wide" htmlFor="parser-description">Описание<textarea id="parser-description" rows={2} value={description} onChange={(event) => setDescription(event.target.value)} /></label>
              <label className="form-field form-field-wide" htmlFor="parser-raw">Исходная строка для проверки<textarea id="parser-raw" rows={5} value={raw} onChange={(event) => setRaw(event.target.value)} /></label>
              <label className="form-field" htmlFor="parser-required">Обязательные поля через запятую<input id="parser-required" value={required} onChange={(event) => setRequired(event.target.value)} /></label>
              <label className="form-field" htmlFor="parser-negative">Отрицательные примеры, по одному на строку<textarea id="parser-negative" rows={2} value={negative} onChange={(event) => setNegative(event.target.value)} /></label>
              <label className="form-field form-field-wide" htmlFor="parser-expected">Ожидаемые поля · JSON<textarea id="parser-expected" className="code-input" rows={5} value={expected} onChange={(event) => setExpected(event.target.value)} /></label>
            </div>
          </Panel>
          <Panel>
            <div className="section-heading"><div><h2>2. Компоненты и слои</h2><p>Литерал / Атом / Композит в JSON, syntax указывается явно</p></div></div>
            <ComponentEditor value={components} onChange={setComponents} />
            <details className="advanced-json"><summary>Расширенный JSON</summary><textarea id="editor-components" className="code-input" rows={10} value={components} onChange={(event) => setComponents(event.target.value)} /></details>
            <div className="form-grid">
              <label className="form-field" htmlFor="editor-layers">Слои · JSON<textarea id="editor-layers" className="code-input" rows={8} value={layers} onChange={(event) => setLayers(event.target.value)} /></label>
              <label className="form-field" htmlFor="editor-schema">Схема записи · JSON<textarea id="editor-schema" className="code-input" rows={8} value={schema} onChange={(event) => setSchema(event.target.value)} /></label>
            </div>
          </Panel>
          <Panel className="editor-actions-panel">
            <div className="editor-actions">
              <button className="button button-primary" disabled={busy} onClick={save}><Save size={16} />{draftId ? "Сохранить изменения" : "Создать draft"}</button>
              <button className="button button-secondary" disabled={busy || !draftId} onClick={() => validate("components")}><ShieldCheck size={16} />Компоненты</button>
              <button className="button button-secondary" disabled={busy || !draftId} onClick={() => validate("release")}><ShieldCheck size={16} />Релиз</button>
              <button className="button button-secondary" disabled={busy || !draftId} onClick={execute}><Play size={16} />Выполнить на строке</button>
              <button className="button button-primary" disabled={busy || !draftId || releaseValidation?.ok !== true || execution?.ok !== true} onClick={publish}><Send size={16} />Опубликовать</button>
            </div>
            {busy && <span className="action-status">Выполняется операция…</span>}
          </Panel>
          <Panel>
            <div className="section-heading"><div><h2>3. Что изменилось</h2><p>Изменения между активным релизом и текущим черновиком</p></div>{diff && <Badge tone="info">+{diff.counts.added ?? 0} · −{diff.counts.removed ?? 0} · Δ{diff.counts.changed ?? 0}</Badge>}</div>
            {!diff && <Empty>Сохраните draft, чтобы увидеть изменения</Empty>}
            {!!diff?.entries.length && <div className="diff-list">{diff.entries.map((entry) => (
              <details key={`${entry.kind}-${entry.name}-${entry.status}`} className="diff-item">
                <summary><Badge tone={entry.status === "added" ? "success" : entry.status === "removed" ? "danger" : "info"}>{diffStatusLabels[entry.status]}</Badge> {entry.kind} · {entry.name}</summary>
                <div className="diff-columns"><div><h4>До</h4><CodeBlock>{pretty(entry.before)}</CodeBlock></div><div><h4>После</h4><CodeBlock>{pretty(entry.after)}</CodeBlock></div></div>
              </details>
            ))}</div>}
          </Panel>
          <Panel>
            <div className="section-heading"><div><h2>4. Результаты проверок</h2><p>Машинные issues в человеческом виде</p></div></div>
            <ValidationResultView title="Компоненты" result={componentValidation} />
            <ValidationResultView title="Релиз" result={releaseValidation} />
            {execution && <div className="execution-result"><h3>Выполнение</h3><div className="summary-badges"><Badge tone={execution.ok ? "success" : "danger"}>{execution.ok ? "успешно" : execution.error}</Badge></div>{execution.ok ? <CodeBlock>{pretty(execution.captures)}</CodeBlock> : <CodeBlock>{pretty({ residual: execution.residual, failing_path: execution.failing_path, remaining_input: execution.remaining_input })}</CodeBlock>}</div>}
            {published && <div className="publish-result"><Badge tone={published.ok ? "success" : "danger"}>{published.ok ? `Опубликовано · релиз ${published.version}` : published.error}</Badge>{published.semantic_index && <span> · {published.semantic_index.mode} · {published.semantic_index.indexed} векторов</span>}</div>}
          </Panel>
        </div>
        <aside className="drafts-sidebar">
          <Panel>
            <div className="section-heading"><div><h2>Черновики</h2><p>Можно продолжить редактирование</p></div><FilePlus2 size={18} /></div>
            {drafts.loading && <Loading />}
            {drafts.error && <ErrorState message={drafts.error} retry={drafts.reload} />}
            {drafts.data?.items.length === 0 && <Empty>Черновиков пока нет</Empty>}
            <div className="draft-list">
              {drafts.data?.items.map((draft) => (
                <button className={draft.draft_id === draftId ? "draft-item draft-item-active" : "draft-item"} key={draft.draft_id} onClick={() => openDraft(draft.draft_id)}>
                  <strong>{draft.draft_id.slice(0, 14)}…</strong>
                  <span>базовый {draft.base_release} · {draftStatusLabels[draft.status] ?? draft.status}</span>
                </button>
              ))}
            </div>
          </Panel>
        </aside>
      </div>
    </>
  );
}

function ValidationResultView({ title, result }: { title: string; result: ValidationResult | null }) {
  if (!result) return null;
  return (
    <div className="validation-result">
      <h3>{title}<Badge tone={result.ok ? "success" : "danger"}>{result.ok ? "ок" : `${result.issues.length} проблем`}</Badge></h3>
      {!!result.issues.length && <ul>{result.issues.map((issue, index) => <li key={index}><strong>{issue.kind} · {issue.error}</strong>{(issue.name || issue.parser_id || issue.field) && <span> · {issue.name || issue.parser_id || issue.field}</span>}{issue.failing_path && <span> · path: {issue.failing_path.join(" → ")}</span>}{issue.remaining_input && <span> · remaining: {issue.remaining_input}</span>}</li>)}</ul>}
    </div>
  );
}
