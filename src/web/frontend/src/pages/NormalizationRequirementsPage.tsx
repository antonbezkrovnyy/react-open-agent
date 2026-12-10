import { useState } from "react";
import { ArrowRight, CheckCircle2, RefreshCw } from "lucide-react";
import { get, useApi } from "../api";
import type { NormalizationRequirement } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel } from "../ui";

const nextActions: Record<string, string[]> = {
  evidence_validated: ["accept", "reject"],
  accepted: ["implement", "reject"],
  implemented: ["regression_pass", "reject"],
  regression_passed: ["activate", "reject"],
  active: ["revalidate"],
};

export default function NormalizationRequirementsPage() {
  const [status, setStatus] = useState("");
  const requirements = useApi<{ items: NormalizationRequirement[]; total: number; current_parser_release: number }>(`/api/normalization/requirements?status=${encodeURIComponent(status)}`);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");

  async function action(item: NormalizationRequirement, operation: string) {
    setBusy(`${item.requirement_id}:${operation}`);
    setError(null);
    try {
      const result = await get<{ ok: boolean; error?: string }>(`/api/normalization/requirements/${encodeURIComponent(item.requirement_id)}/actions`, { method: "POST", body: JSON.stringify({ action: operation, note }) });
      if (!result.ok) throw new Error(result.error || "Requirement action failed");
      setNote("");
      requirements.reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(null);
    }
  }

  return <>
    <PageHeader eyebrow="NORMALIZER → PARSER" title="Extraction Requirements" description="Typed просьбы о недостающем capture с Evidence, golden tests и versioned lifecycle. Смысловые normalized fields остаются ответственностью Normalizer." actions={<button className="button button-secondary" onClick={requirements.reload}><RefreshCw size={15} /> Обновить</button>} />
    <Panel className="filters-panel"><div className="filters-row"><label className="select-label">Статус<select value={status} onChange={(event) => setStatus(event.target.value)}><option value="">Все</option><option value="evidence_validated">Evidence validated</option><option value="accepted">Accepted</option><option value="implemented">Implemented</option><option value="regression_passed">Regression passed</option><option value="active">Active</option><option value="rejected">Rejected</option></select></label><label className="form-field">Note для transition<input value={note} onChange={(event) => setNote(event.target.value)} placeholder="Основание или ссылка на regression" /></label><Badge tone="info">Parser R{requirements.data?.current_parser_release ?? "…"}</Badge></div></Panel>
    {error && <div className="error-summary" role="alert">{error}</div>}
    {requirements.loading && <Loading />}
    {requirements.error && <ErrorState message={requirements.error} retry={requirements.reload} />}
    {requirements.data?.items.length === 0 && <Empty>Requirements не найдены</Empty>}
    <div className="requirement-list">{requirements.data?.items.map((item) => <Panel key={item.requirement_id}><div className="section-heading"><div><div className="editor-actions"><Badge tone="violet">{item.status}</Badge><Badge tone="neutral">rev {item.revision}</Badge>{item.stale && <Badge tone="danger">stale</Badge>}<Badge tone="info">{item.family_id}</Badge></div><h2 className="mono">{item.parser_id} → {item.field}</h2><p>{item.requirement_id}</p></div><ArrowRight size={20} /></div><div className="requirement-metrics"><span>Expected: <strong>{String(item.expected_contract.type ?? "—")}</strong></span><span>Coverage: <strong>{item.evidence.coverage ?? "—"}</strong></span><span>Golden tests: <strong>{item.golden_tests.length}</strong></span><span>Base Parser: <strong>R{item.parser_release}</strong></span></div><div className="editor-actions">{(nextActions[item.status] ?? []).map((operation) => <button key={operation} className="button button-secondary" disabled={busy !== null} onClick={() => void action(item, operation)}><CheckCircle2 size={14} /> {busy === `${item.requirement_id}:${operation}` ? "Выполняется…" : operation}</button>)}</div><details className="advanced-json"><summary>Evidence, golden tests и impact</summary><CodeBlock>{JSON.stringify({ expected_contract: item.expected_contract, evidence: item.evidence, golden_tests: item.golden_tests, impact: item.impact, history: item.history }, null, 2)}</CodeBlock></details></Panel>)}</div>
  </>;
}
