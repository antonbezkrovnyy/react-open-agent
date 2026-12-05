import { useState } from "react";
import { Check, ClipboardCheck, Play, RefreshCw, X } from "lucide-react";
import { get, useApi } from "../api";
import type { ParserItem } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel } from "../ui";

type Requirement = {
  requirement_id: string;
  parser_id: string;
  family_id: string;
  field: string;
  expected_contract: { type: string; nullable: boolean; minimum: number | null; maximum: number | null; grammar: string; source_capture: string | null; keep_raw: boolean };
  evidence: { sample_rows: string[]; coverage: number };
  golden_tests: { raw: string; expected: Record<string, unknown> }[];
  impact: { blocked_records: number; family_volume: number; consumer: string; priority: string };
  status: string;
  base_parser_release: number;
  parser_release: number;
  current_parser_release?: number;
  stale?: boolean;
  stale_active?: boolean;
  revision: number;
  history: { from_status: string; to_status: string; at: string; parser_release: number; note: string }[];
};

const actionLabels: Record<string, string> = {
  accept: "Принять",
  implement: "Проверить implementation",
  regression_pass: "Regression passed",
  activate: "Активировать",
};

export default function RequirementsPage() {
  const parsers = useApi<{ items: ParserItem[] }>("/api/parsers");
  const [parserFilter, setParserFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const requirements = useApi<{ items: Requirement[]; total: number }>(`/api/normalization/requirements?parser_id=${encodeURIComponent(parserFilter)}&status=${statusFilter}`);
  const [parserId, setParserId] = useState("");
  const [field, setField] = useState("");
  const [type, setType] = useState("string");
  const [grammar, setGrammar] = useState("");
  const [sourceCapture, setSourceCapture] = useState("");
  const [coverage, setCoverage] = useState(0.95);
  const [blocked, setBlocked] = useState(1);
  const [familyVolume, setFamilyVolume] = useState(1);
  const [consumer, setConsumer] = useState("");
  const [priority, setPriority] = useState("normal");
  const [raw, setRaw] = useState("");
  const [expected, setExpected] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function create() {
    setBusy(true);
    setError(null);
    try {
      const result = await get<{ ok: boolean; error?: string; errors?: string[] }>("/api/normalization/requirements", {
        method: "POST",
        body: JSON.stringify({
          parser_id: parserId,
          field,
          expected_contract: {
            type,
            nullable: false,
            grammar,
            source_capture: sourceCapture || null,
            keep_raw: Boolean(sourceCapture),
          },
          evidence: { sample_rows: [raw], coverage },
          golden_tests: [{ raw, expected: { [field]: expected } }],
          impact: { blocked_records: blocked, family_volume: familyVolume, consumer, priority },
        }),
      });
      if (!result.ok) throw new Error([result.error, ...(result.errors ?? [])].filter(Boolean).join(": "));
      setField("");
      setGrammar("");
      setSourceCapture("");
      setRaw("");
      setExpected("");
      requirements.reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function action(requirementId: string, action: string) {
    setBusy(true);
    setError(null);
    try {
      const result = await get<{ ok: boolean; error?: string; errors?: string[] }>(`/api/normalization/requirements/${requirementId}/actions`, {
        method: "POST",
        body: JSON.stringify({ action, note }),
      });
      if (!result.ok) throw new Error([result.error, ...(result.errors ?? [])].filter(Boolean).join(": "));
      setNote("");
      requirements.reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  const nextAction: Record<string, string> = {
    evidence_validated: "accept",
    implemented: "regression_pass",
    regression_passed: "activate",
  };
  return <>
    <PageHeader
      eyebrow="NORMALIZER → PARSER · TYPED CONTRACT"
      title="Extraction Requirements"
      description="Normalizer требует только поля, не смыслы. Каждый запрос содержит Evidence, golden tests, coverage и impact; lifecycle исполняется кодом и версионируется."
      actions={<button className="button button-secondary" onClick={requirements.reload}><RefreshCw size={15} /> Обновить</button>}
    />
    {error && <div className="error-summary" role="alert">{error}</div>}
    <Panel>
      <div className="section-heading"><div><h2>Новое требование</h2><p>Pre-gate отклонит дубликат, уже извлечённое поле, низкое coverage или значение, которого нет в RAW</p></div><Badge tone="violet">proposal</Badge></div>
      <div className="form-grid">
        <label className="form-field">Parser<select value={parserId} onChange={(event) => setParserId(event.target.value)}><option value="">Выберите parser</option>{parsers.data?.items.map((item) => <option key={item.parser_id} value={item.parser_id}>{item.parser_id}</option>)}</select></label>
        <label className="form-field">Поле<input value={field} onChange={(event) => setField(event.target.value)} placeholder="source_port" /></label>
        <label className="form-field">Тип<select value={type} onChange={(event) => setType(event.target.value)}><option value="string">string</option><option value="integer">integer</option><option value="number">number</option><option value="boolean">boolean</option><option value="ip">ip</option><option value="timestamp">timestamp</option><option value="json">json</option></select></label>
        <label className="form-field">Исходный capture<input value={sourceCapture} onChange={(event) => setSourceCapture(event.target.value)} placeholder="$.protocol_token — только для разложения" /></label>
        <label className="form-field form-field-wide">Grammar разложения<input className="mono" value={grammar} onChange={(event) => setGrammar(event.target.value)} placeholder="^ssh([12])$ → group(1); исходный capture сохраняется" /></label>
        <label className="form-field">Coverage<input type="number" min={0} max={1} step={0.01} value={coverage} onChange={(event) => setCoverage(Number(event.target.value))} /></label>
        <label className="form-field">Blocked records<input type="number" min={1} step={1} value={blocked} onChange={(event) => setBlocked(Number(event.target.value))} /></label>
        <label className="form-field">Family volume<input type="number" min={1} step={1} value={familyVolume} onChange={(event) => setFamilyVolume(Number(event.target.value))} /></label>
        <label className="form-field">Consumer<input value={consumer} onChange={(event) => setConsumer(event.target.value)} placeholder="detection.sshv1_forbidden" /></label>
        <label className="form-field">Priority<select value={priority} onChange={(event) => setPriority(event.target.value)}><option value="low">low</option><option value="normal">normal</option><option value="high">high</option></select></label>
        <label className="form-field form-field-wide">RAW golden test<textarea className="code-input" rows={3} value={raw} onChange={(event) => setRaw(event.target.value)} /></label>
        <label className="form-field">Ожидаемое значение<input value={expected} onChange={(event) => setExpected(event.target.value)} placeholder="Значение должно присутствовать в RAW" /></label>
      </div>
      <div className="editor-actions"><button className="button button-primary" disabled={busy || !parserId || !field || !raw || !expected || !consumer.trim() || Boolean(sourceCapture && !grammar.trim())} onClick={create}><ClipboardCheck size={15} /> Проверить и создать</button></div>
    </Panel>
    <Panel className="filters-panel"><div className="filters-row"><label className="select-label">Parser<select value={parserFilter} onChange={(event) => setParserFilter(event.target.value)}><option value="">Все</option>{parsers.data?.items.map((item) => <option key={item.parser_id} value={item.parser_id}>{item.parser_id}</option>)}</select></label><label className="select-label">Статус<select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}><option value="">Все</option>{["proposed", "evidence_validated", "accepted", "implemented", "regression_passed", "active", "rejected"].map((item) => <option key={item}>{item}</option>)}</select></label></div></Panel>
    {requirements.loading && <Loading />}
    {requirements.error && <ErrorState message={requirements.error} retry={requirements.reload} />}
    {requirements.data && <Panel><div className="section-heading"><div><h2>Requirements · {requirements.data.total}</h2><p>Изменения только через versioned transitions; конфликт revision отклоняется</p></div></div>
      {!requirements.data.items.length && <Empty>Требований нет</Empty>}
      <div className="requirement-list">{requirements.data.items.map((item) => <article className="feedback-card" key={item.requirement_id}>
        <div className="feedback-card-header"><div><div className="editor-actions"><Badge tone="violet">{item.field}</Badge><Badge tone="info">{item.expected_contract.type}</Badge><Badge tone={item.status === "active" ? "success" : "neutral"}>{item.status}</Badge>{(item.stale || item.stale_active) && <Badge tone="danger">stale parser release</Badge>}<Badge tone="neutral">revision {item.revision}</Badge></div><h3>{item.parser_id}</h3></div><small>{item.requirement_id.slice(0, 12)}</small></div>
        <div className="requirement-metrics"><span>Coverage <strong>{Math.round(item.evidence.coverage * 100)}%</strong></span><span>Blocked <strong>{item.impact.blocked_records}</strong></span><span>Consumer <strong className="mono">{item.impact.consumer}</strong></span><span>Base R{item.base_parser_release}</span><span>Parser R{item.parser_release}{item.current_parser_release !== undefined ? ` · current R${item.current_parser_release}` : ""}</span></div>
        {item.expected_contract.source_capture && <p className="description">Разложение <code>{item.expected_contract.source_capture}</code>: <code>{item.expected_contract.grammar}</code>; исходный capture сохраняется.</p>}
        <details><summary>Golden tests · {item.golden_tests.length}</summary><CodeBlock>{JSON.stringify(item.golden_tests, null, 2)}</CodeBlock></details>
        <details><summary>Transition history</summary><CodeBlock>{JSON.stringify(item.history, null, 2)}</CodeBlock></details>
        {!["active", "rejected"].includes(item.status) && <label className="form-field">Комментарий к transition<input value={note} onChange={(event) => setNote(event.target.value)} placeholder="Причина или результат проверки" /></label>}
        {item.status === "accepted" && <div className="editor-actions"><button className="button button-secondary" disabled={busy} onClick={() => action(item.requirement_id, "implement")}><Play size={14} /> Проверить implementation</button></div>}
        {nextAction[item.status] && item.status !== "accepted" && <button className="button button-secondary" disabled={busy} onClick={() => action(item.requirement_id, nextAction[item.status])}><Check size={14} /> {actionLabels[nextAction[item.status]]}</button>}
        {item.stale_active && <button className="button button-secondary" disabled={busy} onClick={() => action(item.requirement_id, "revalidate")}><RefreshCw size={14} /> Повторить validation на текущем parser</button>}
        {item.status === "accepted" && <span className="description">Implementation требует нового parser release с полем и проходящими golden tests.</span>}
        {!["active", "rejected"].includes(item.status) && <button className="text-button text-danger" disabled={busy || !note.trim()} onClick={() => action(item.requirement_id, "reject")}><X size={14} /> Отклонить</button>}
      </article>)}</div>
    </Panel>}
  </>;
}
