import { useState } from "react";
import { Moon, Play, RefreshCw, ShieldCheck, WandSparkles } from "lucide-react";
import { get, useApi } from "../api";
import type { DreamCandidate, DreamReport, ValidationResult } from "../types";
import { Badge, Empty, ErrorState, Loading, PageHeader, Panel, Stat } from "../ui";

const kindLabels: Record<DreamCandidate["kind"], string> = {
  duplicate_components: "Дубли",
  unused_component: "Не используется",
  missing_description: "Описание",
  field_type_conflict: "Тип поля",
  localization: "Локализация",
};

export default function DreamPage() {
  const report = useApi<DreamReport>("/api/dream/report");
  const [proposals, setProposals] = useState<Record<string, string>>({});
  const [proposalErrors, setProposalErrors] = useState<Record<string, string>>({});
  const [proposalBusy, setProposalBusy] = useState<string | null>(null);
  const [replay, setReplay] = useState<ValidationResult | null>(null);

  async function runReplay() {
    setReplay(await get<ValidationResult>("/api/dream/replay", { method: "POST" }));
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

  return (
    <>
      <PageHeader
        eyebrow="READ-ONLY CONSOLIDATION"
        title="Dream"
        description="Поиск способов сократить и актуализировать ядро Registry. Анализ не вызывает модель, не создаёт draft и не меняет активный release."
        actions={<div className="editor-actions"><button className="button button-secondary" onClick={report.reload}><RefreshCw size={15} /> Обновить анализ</button><button className="button button-secondary" onClick={runReplay}><Play size={15} /> Regression replay</button></div>}
      />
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
              {!!Object.keys(candidate.references).length && <p className="description">Ссылки: {Object.entries(candidate.references).map(([name, usage]) => `${name}: ${usage.parsers.length} parsers, ${usage.composites.length} composites`).join(" · ")}</p>}
              <div className="editor-actions"><button className="button button-secondary" disabled={proposalBusy !== null} onClick={() => void propose(candidate)}><WandSparkles size={14} /> {proposalBusy === candidate.candidate_id ? "Агент проверяет…" : "Предложить решение"}</button></div>
              {proposalErrors[candidate.candidate_id] && <p className="text-danger">Агент: {proposalErrors[candidate.candidate_id]}</p>}
              {proposals[candidate.candidate_id] && <div className="advisor-message advisor-message-advisor"><strong>Предложение агента</strong><p>{proposals[candidate.candidate_id]}</p></div>}
            </div>
          </div>)}
        </Panel>
        <Panel className="quality-note">
          <strong>Следующая стадия Dream</strong>
          <p>После review кандидаты могут стать отдельным draft. Объединение, переименование или удаление потребует обновления ссылок, полного replay без модели и Components/Release validation. Эта страница не применяет изменений.</p>
        </Panel>
      </>}
    </>
  );
}
