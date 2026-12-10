import { useState } from "react";
import { Moon, Play, RefreshCw, ShieldCheck, WandSparkles } from "lucide-react";
import { get, useApi } from "../api";
import type { DreamApplyReport, DreamCandidate, DreamReport, ValidationResult } from "../types";
import { Badge, Empty, ErrorState, Loading, PageHeader, Panel, Stat } from "../ui";

const kindLabels: Record<string, string> = {
  duplicate_components: "Дубли",
  unused_component: "Не используется",
  missing_description: "Описание",
  field_type_conflict: "Тип поля",
  localization: "Локализация",
  capture_mutation: "Capture probe",
  recovery_needed: "Recovery",
};

function usageReferences(candidate: DreamCandidate) {
  return Object.entries(candidate.references).flatMap(([name, value]) => {
    if (typeof value !== "object" || value === null) return [];
    const usage = value as { parsers?: unknown; composites?: unknown };
    if (!Array.isArray(usage.parsers) || !Array.isArray(usage.composites)) return [];
    return `${name}: ${usage.parsers.length} parsers, ${usage.composites.length} composites`;
  }).join(" · ");
}

function componentTotal(counts: { literals: number; atoms: number; composites: number }) {
  return counts.literals + counts.atoms + counts.composites;
}

export default function DreamPage({ onApplied = () => {} }: { onApplied?: () => void }) {
  const report = useApi<DreamReport>("/api/dream/report");
  const [proposals, setProposals] = useState<Record<string, string>>({});
  const [proposalErrors, setProposalErrors] = useState<Record<string, string>>({});
  const [proposalBusy, setProposalBusy] = useState<string | null>(null);
  const [replay, setReplay] = useState<ValidationResult | null>(null);
  const [applyReport, setApplyReport] = useState<DreamApplyReport | null>(null);
  const [applyBusy, setApplyBusy] = useState(false);
  const [applyError, setApplyError] = useState<string | null>(null);

  async function runReplay() {
    setReplay(await get<ValidationResult>("/api/dream/replay", { method: "POST" }));
  }

  async function runApply() {
    if (!window.confirm("Dream проверит Evidence, обработает typed feedback, компактизирует компоненты, переведёт описания и удалит published drafts. Может вызвать модель и опубликовать новые releases. Продолжить?")) return;
    setApplyBusy(true);
    setApplyError(null);
    try {
      const result = await get<DreamApplyReport>("/api/dream/apply", { method: "POST" });
      setApplyReport(result);
      if (result.error) setApplyError(result.error);
      else if (!result.application?.ok) setApplyError("Dream завершился с ошибками. Проверьте этапы в отчёте ниже.");
      report.reload();
      onApplied();
    } catch (reason) {
      setApplyError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setApplyBusy(false);
    }
  }

  async function propose(candidate: DreamCandidate) {
    setProposalBusy(candidate.candidate_id);
    setProposalErrors((current) => ({ ...current, [candidate.candidate_id]: "" }));
    try {
      const result = await get<{ ok: boolean; text?: string; error?: string }>("/api/advisor/chat", {
        method: "POST",
        body: JSON.stringify({
          message: `Обработай кандидата Dream и предложи решение. Сначала проверь связанные сущности через inspect и их Evidence. Ответь по-русски: диагноз, минимальное изменение, риски и способ проверки. Ничего не сохраняй и не публикуй. Кандидат: ${JSON.stringify(candidate)}`,
          raw: "",
          work: {},
        }),
      });
      if (!result.ok) throw new Error(result.error || "Агент недоступен");
      setProposals((current) => ({ ...current, [candidate.candidate_id]: result.text || "Нет ответа" }));
    } catch (reason) {
      setProposalErrors((current) => ({ ...current, [candidate.candidate_id]: reason instanceof Error ? reason.message : String(reason) }));
    } finally {
      setProposalBusy(null);
    }
  }

  const application = applyReport?.application;
  const resolvedFeedback = application?.feedback.extraction.items.filter((item) => item.status === "resolved").length ?? 0;

  return (
    <>
      <PageHeader
        eyebrow="DREAM MAINTENANCE"
        title="Dream"
        description="Read-only анализ кандидатов и явно запускаемое обслуживание Registry: recovery, typed feedback, компактизация, локализация и очистка published drafts."
        actions={<div className="editor-actions"><button className="button" disabled={applyBusy || report.loading} onClick={() => void runApply()}><Moon size={15} /> {applyBusy ? "Dream работает…" : "Запустить Dream"}</button><button className="button button-secondary" disabled={applyBusy} onClick={report.reload}><RefreshCw size={15} /> Обновить анализ</button><button className="button button-secondary" disabled={applyBusy} onClick={runReplay}><Play size={15} /> Regression replay</button></div>}
      />
      {applyBusy && <Panel><Loading label="Dream применяет изменения и проверяет активный release…" /></Panel>}
      {applyError && <Panel><Badge tone="danger">Dream error</Badge><p className="text-danger">{applyError}</p></Panel>}
      {application && <Panel>
        <div className="section-heading"><div><h2>Результат Dream</h2><p>Фактические действия и проверки на активном release.</p></div><Badge tone={application.ok ? "success" : "danger"}>{application.ok ? "Dream passed" : "Dream completed with errors"}</Badge></div>
        <div className="stats-grid">
          <Stat label="Проверено RAW" value={application.verification.covered} hint={`${application.recovery.covered_without_model} покрыто без модели`} />
          <Stat label="Research" value={application.recovery.researched.length} hint={`${application.recovery.model_calls} calls · ${application.recovery.total_tokens} tokens`} />
          <Stat label="Feedback" value={resolvedFeedback} hint={`${application.feedback.inbox} в inbox · ${application.feedback.deferred.length} deferred`} />
          <Stat label="Компоненты" value={`${componentTotal(application.compaction.compaction.before)} → ${componentTotal(application.compaction.compaction.after)}`} hint={`${application.compaction.compaction.before.literals + application.compaction.compaction.before.atoms + application.compaction.compaction.before.composites} до · ${application.compaction.compaction.after.literals + application.compaction.compaction.after.atoms + application.compaction.compaction.after.composites} после`} />
          <Stat label="Переведено" value={(application.localization.translated?.length ?? 0) + (application.localization.research?.text_fields ?? 0)} hint={`${application.localization.english_descriptions ?? 0} EN · ${application.localization.research?.records ?? 0} Research · ${application.localization.total_tokens} tokens`} />
          <Stat label="Удалено drafts" value={application.draft_cleanup.deleted.length} hint="Только published с сохранённым release" />
        </div>
        {application.recovery.failures.length > 0 && <p className="text-danger">Recovery failures: {application.recovery.failures.length}</p>}
        {application.feedback.extraction.items.filter((item) => item.status !== "resolved").map((item) => <p className="text-danger" key={item.feedback_id}>Feedback #{item.feedback_id}: {item.errors?.join(", ") || item.status}</p>)}
        {!application.compaction.ok && <p className="text-danger">Компактизация: {application.compaction.error}</p>}
        {!application.localization.ok && <p className="text-danger">Локализация: {application.localization.error}</p>}
        {!application.draft_cleanup.ok && <p className="text-danger">Очистка drafts завершилась с ошибкой</p>}
        {!application.verification.ok && <p className="text-danger">Непокрытых после Dream: {application.verification.unresolved.length}</p>}
      </Panel>}
      {replay && <Panel><Badge tone={replay.ok ? "success" : "danger"}>{replay.ok ? "Replay passed" : "Replay failed"}</Badge><span className="description"> Evidence: {replay.evidence}; изменений нет</span></Panel>}
      {report.loading && <Loading label="Анализируем активный release…" />}
      {report.error && <ErrorState message={report.error} retry={report.reload} />}
      {report.data && <>
        <div className="stats-grid">
          <Stat label="Release" value={report.data.release} icon={<Moon size={21} />} hint="Только текущий активный снимок" />
          <Stat label="Кандидаты" value={report.data.summary.candidates} icon={<ShieldCheck size={21} />} hint="Требуют человеческого review" />
          <Stat label="Дубли" value={report.data.summary.duplicate_components} hint="Одинаковые значения или grammar" />
          <Stat label="Не используются" value={report.data.summary.unused_components} hint="Недостижимы из parser" />
          <Stat label="Нужен перевод" value={report.data.summary.english_descriptions} hint="Английские описания без русского текста" />
          {report.data.summary.model_english_descriptions !== undefined && <Stat label="Нужен English" value={report.data.summary.model_english_descriptions} hint="Нет английского текста для model/semantic index" />}
          {report.data.summary.research_translations !== undefined && <Stat label="Research RU" value={report.data.summary.research_translations} hint="Исследования без русской пользовательской копии" />}
          {report.data.summary.proposals !== undefined && <Stat label="Предложения" value={report.data.summary.proposals} hint="Конкретные сигналы извне: нормализатор или ручной ввод" />}
        </div>
        <Panel>
          <div className="section-heading"><div><h2>Кандидаты на консолидацию</h2><p>{report.data.note}</p></div><Badge tone="info">read-only · {report.data.trigger ?? "manual"}</Badge></div>
          {!report.data.candidates.length && <Empty>Объективных кандидатов не найдено</Empty>}
          {report.data.candidates.map((candidate) => <div className="analysis-row" key={candidate.candidate_id}>
            <div>
              <div className="editor-actions"><Badge tone="violet">{kindLabels[candidate.kind] ?? candidate.kind}</Badge>{candidate.origin && candidate.origin !== "consolidation" && <Badge tone="neutral">{candidate.origin}</Badge>}<strong>{candidate.title}</strong><small className="mono">{candidate.candidate_id}</small></div>
              <p><strong className="mono">{candidate.entities.slice(0, candidate.kind === "localization" ? 12 : candidate.entities.length).join(", ")}{candidate.kind === "localization" && candidate.entities.length > 12 ? ` … ещё ${candidate.entities.length - 12}` : ""}</strong></p>
              <p>{candidate.reason}</p>
              <small>{candidate.action}</small>
              {!!usageReferences(candidate) && <p className="description">Ссылки: {usageReferences(candidate)}</p>}
              <div className="editor-actions"><button className="button button-secondary" disabled={proposalBusy !== null || applyBusy} onClick={() => void propose(candidate)}><WandSparkles size={14} /> {proposalBusy === candidate.candidate_id ? "Агент проверяет…" : "Предложить решение"}</button></div>
              {proposalErrors[candidate.candidate_id] && <p className="text-danger">Агент: {proposalErrors[candidate.candidate_id]}</p>}
              {proposals[candidate.candidate_id] && <div className="advisor-message advisor-message-advisor"><strong>Предложение агента</strong><p>{proposals[candidate.candidate_id]}</p></div>}
            </div>
          </div>)}
        </Panel>
        <Panel className="quality-note">
          <strong>Границы применения</strong>
          <p>Кнопка запускает recovery и maintenance через обычную release validation. Capture-mutation кандидаты остаются диагностическими сигналами и сами не меняют Registry. Активные, rejected и stale drafts сохраняются.</p>
        </Panel>
      </>}
    </>
  );
}
