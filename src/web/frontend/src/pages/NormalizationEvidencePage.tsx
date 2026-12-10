import { useState } from "react";
import { FileText, Play, RefreshCw } from "lucide-react";
import { get, useApi } from "../api";
import type { Lineage, NormalizationEvidence } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel, SearchBox } from "../ui";

type EvidenceExecution = {
  ok: boolean;
  raw: string;
  captures: Record<string, unknown>;
  normalized: Record<string, unknown>;
  unused_captures: Record<string, unknown>;
  lineage: Lineage[];
  errors: string[];
};

export default function NormalizationEvidencePage() {
  const [parserId, setParserId] = useState("");
  const evidence = useApi<{ items: NormalizationEvidence[]; total: number }>(`/api/normalization/evidence?parser_id=${encodeURIComponent(parserId)}&limit=200`);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<NormalizationEvidence | null>(null);
  const [result, setResult] = useState<EvidenceExecution | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function open(item: NormalizationEvidence) {
    if (selected === item.evidence_id) {
      setSelected(null);
      setDetail(null);
      setResult(null);
      return;
    }
    setSelected(item.evidence_id);
    setDetail(null);
    setResult(null);
    setError(null);
    setBusy(true);
    try {
      const [stored, execution] = await Promise.all([
        get<NormalizationEvidence>(`/api/normalization/evidence/${encodeURIComponent(item.evidence_id)}`),
        get<EvidenceExecution>(`/api/normalization/evidence/${encodeURIComponent(item.evidence_id)}/normalize`, { method: "POST" }),
      ]);
      setDetail(stored);
      setResult(execution);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return <>
    <PageHeader eyebrow="OWN NORMALIZATION DATABASE" title="Evidence" description="Собственные записи Normalizer с Parser release/schema pins, captures, trace и явным context. Replay и Dream используют именно эту БД." actions={<button className="button button-secondary" onClick={evidence.reload}><RefreshCw size={15} /> Обновить</button>} />
    <Panel className="filters-panel"><div className="filters-row"><SearchBox value={parserId} onChange={setParserId} placeholder="Фильтр по parser_id" /><Badge tone="info">{evidence.data?.total ?? 0} записей</Badge></div></Panel>
    <Panel className="table-panel">
      <div className="section-heading"><div><h2>Сохранённые наблюдения</h2><p>Нажмите на строку для детерминированного normalize и проверки lineage</p></div></div>
      {evidence.loading && <Loading />}
      {evidence.error && <ErrorState message={evidence.error} retry={evidence.reload} />}
      {evidence.data?.items.length === 0 && <Empty><FileText size={18} /> Evidence пока не сохранены</Empty>}
      {!!evidence.data?.items.length && <div className="table-scroll"><table className="schema-table"><thead><tr><th>RAW</th><th>Parser</th><th>Release / schema</th><th>Expected</th><th>Источник</th><th>Создано</th></tr></thead><tbody>{evidence.data.items.map((item) => <tr key={item.evidence_id} className={selected === item.evidence_id ? "selected-row clickable-row" : "clickable-row"} onClick={() => void open(item)}><td><code className="raw-cell">{item.raw}</code></td><td className="mono">{item.parser_id}</td><td>R{item.parser_release}<span className="field-description mono">{item.parser_schema_version}</span></td><td>{Object.keys(item.expected).length} полей</td><td><Badge tone="neutral">{item.source}</Badge></td><td className="nowrap">{new Date(item.created_at).toLocaleString("ru-RU")}</td></tr>)}</tbody></table></div>}
    </Panel>
    {selected && <Panel><div className="section-heading"><div><h2>Evidence {selected.slice(0, 12)}…</h2><p>Stored captures сверяются с новым детерминированным Parser execution</p></div><Badge tone={result?.ok ? "success" : "info"}><Play size={13} /> {busy ? "выполняется" : result?.ok ? "passed" : "проверка"}</Badge></div>{busy && <Loading />}{error && <ErrorState message={error} />}{result && <div className="normalization-workspace-result">{!!result.errors.length && <div className="error-summary">{result.errors.join("\n")}</div>}<div className="release-composition"><section><h3>Normalized fields</h3><CodeBlock>{JSON.stringify(result.normalized, null, 2)}</CodeBlock></section><section><h3>Captures</h3><CodeBlock>{JSON.stringify(result.captures, null, 2)}</CodeBlock></section><section><h3>Unused captures</h3><CodeBlock>{JSON.stringify(result.unused_captures, null, 2)}</CodeBlock></section><section><h3>Lineage</h3><CodeBlock>{JSON.stringify(result.lineage, null, 2)}</CodeBlock></section></div></div>}{detail && <details className="advanced-json"><summary>Исходная Evidence запись и Parser trace</summary><CodeBlock>{JSON.stringify(detail, null, 2)}</CodeBlock></details>}</Panel>}
  </>;
}
