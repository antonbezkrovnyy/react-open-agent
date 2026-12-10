import { useState } from "react";
import { ArrowRight, Moon, Play, RefreshCw, ShieldCheck, WandSparkles } from "lucide-react";
import { get, useApi } from "../api";
import type { NormalizationDreamCandidate, NormalizationDreamReport } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel, Stat } from "../ui";

export default function NormalizationDreamPage({ onApplied = () => {} }: { onApplied?: () => void }) {
  const report = useApi<NormalizationDreamReport>("/api/normalization/dream/report");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [replay, setReplay] = useState<Record<string, unknown> | null>(null);
  const [application, setApplication] = useState<NormalizationDreamReport["application"] | null>(null);
  const [proposals, setProposals] = useState<Record<string, string>>({});

  async function runReplay() {
    setBusy("replay");
    setError(null);
    try {
      setReplay(await get<Record<string, unknown>>("/api/normalization/dream/replay", { method: "POST" }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(null); }
  }

  async function apply() {
    if (!window.confirm("Dream использует только собственную Normalization БД и Parser schema pins. Он может локализовать описания и опубликовать новый Normalization release после replay и validation. Продолжить?")) return;
    setBusy("apply");
    setError(null);
    try {
      const result = await get<NormalizationDreamReport>("/api/normalization/dream/apply", { method: "POST" });
      setApplication(result.application ?? null);
      if (!result.application?.ok) setError("Dream завершился с ошибками; активный release проверьте в отчёте.");
      report.reload();
      onApplied();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(null); }
  }

  async function suggest(candidate: NormalizationDreamCandidate) {
    setBusy(candidate.candidate_id);
    setError(null);
    try {
      const result = await get<{ ok: boolean; text?: string; error?: string }>("/api/normalization/dream/suggest", { method: "POST", body: JSON.stringify({ candidate_id: candidate.candidate_id }) });
      if (!result.ok) throw new Error(result.error || "Agent недоступен");
      setProposals((current) => ({ ...current, [candidate.candidate_id]: result.text || "Нет ответа" }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(null); }
  }

  async function sendToParser(candidate: NormalizationDreamCandidate) {
    setBusy(candidate.candidate_id);
    setError(null);
    try {
      const result = await get<{ ok: boolean; error?: string }>("/api/normalization/dream/send-to-parser", { method: "POST", body: JSON.stringify({ candidate_id: candidate.candidate_id }) });
      if (!result.ok) throw new Error(result.error || "Не удалось создать Extraction Requirement");
      window.location.hash = "normalization-requirements";
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(null); }
  }

  return <>
    <PageHeader eyebrow="DETERMINISTIC NORMALIZATION MAINTENANCE" title="Normalizer Dream" description="Собственная БД, общие Transform/Component compaction, полный Evidence replay и независимая публикация. Corpus и replay-файлы не передаются." actions={<div className="editor-actions"><button className="button button-primary" disabled={busy !== null} onClick={() => void apply()}><Moon size={15} /> {busy === "apply" ? "Dream работает…" : "Запустить Dream"}</button><button className="button button-secondary" disabled={busy !== null} onClick={report.reload}><RefreshCw size={15} /> Обновить</button><button className="button button-secondary" disabled={busy !== null} onClick={() => void runReplay()}><Play size={15} /> Replay</button></div>} />
    {error && <div className="error-summary" role="alert">{error}</div>}
    {application && <Panel><div className="section-heading"><div><h2>Результат применения</h2><p>Фактические model metrics, replay и publication активного release</p></div><Badge tone={application.ok ? "success" : "danger"}>{application.ok ? "passed" : "completed with errors"}</Badge></div><div className="stats-grid"><Stat label="Replay checks" value={application.equivalence.checks} hint={`${application.equivalence.issues.length} issues`} /><Stat label="Publication" value={`R${application.publication.version}`} hint={application.publication.status} /><Stat label="Discovery" value={application.discovery.model_calls} hint={`${application.discovery.total_tokens} tokens · ${application.discovery.status ?? "executed"}`} /><Stat label="Localization" value={application.localization.model_calls} hint={`${application.localization.total_tokens} tokens · ${application.localization.status}`} /><Stat label="Feedback closed" value={application.feedback.resolved.length} hint={`${application.feedback.deferred.length} deferred`} /><Stat label="Draft cleanup" value={application.draft_cleanup.deleted} hint="Только published с совпадающим hash" /></div>{application.semantic_compaction.error && <p className="text-danger">{application.semantic_compaction.error}</p>}<CodeBlock>{JSON.stringify(application, null, 2)}</CodeBlock></Panel>}
    {replay && <Panel><Badge tone={replay.ok ? "success" : "danger"}>{replay.ok ? "Replay passed" : "Replay failed"}</Badge><CodeBlock>{JSON.stringify(replay, null, 2)}</CodeBlock></Panel>}
    {report.loading && <Loading label="Анализируем Normalization release…" />}
    {report.error && <ErrorState message={report.error} retry={report.reload} />}
    {report.data && <><div className="stats-grid"><Stat label="Release" value={report.data.release} hint={`Parser R${report.data.parser_release}`} icon={<Moon size={21} />} /><Stat label="Кандидаты" value={report.data.summary.candidates} icon={<ShieldCheck size={21} />} /><Stat label="Дубли" value={report.data.summary.duplicates} /><Stat label="Не используются" value={report.data.summary.unused} /><Stat label="Stale pins" value={report.data.summary.stale_profiles} /><Stat label="Evidence gaps" value={report.data.summary.missing_evidence} /></div><Panel><div className="section-heading"><div><h2>Кандидаты</h2><p>{report.data.note}</p></div><Badge tone="violet">read-only analysis</Badge></div>{!report.data.candidates.length && <Empty>Объективных кандидатов не найдено</Empty>}{report.data.candidates.map((candidate) => <div className="analysis-row" key={candidate.candidate_id}><div><div className="editor-actions"><Badge tone="violet">{candidate.kind}</Badge><strong>{candidate.title}</strong><small className="mono">{candidate.candidate_id}</small></div><p><strong className="mono">{candidate.entities.join(", ")}</strong></p><p>{candidate.reason}</p><small>{candidate.action}</small><div className="editor-actions"><button className="button button-secondary" disabled={busy !== null} onClick={() => void suggest(candidate)}><WandSparkles size={14} /> {busy === candidate.candidate_id ? "Агент проверяет…" : "Предложить решение"}</button>{candidate.kind === "extraction_requirement" && <button className="button button-secondary" disabled={busy !== null} onClick={() => void sendToParser(candidate)}><ArrowRight size={14} /> Создать Parser requirement</button>}</div>{proposals[candidate.candidate_id] && <div className="advisor-message advisor-message-advisor"><strong>Предложение агента</strong><p>{proposals[candidate.candidate_id]}</p></div>}</div></div>)}</Panel></>}
  </>;
}
