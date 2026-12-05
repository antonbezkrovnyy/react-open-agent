import { useState } from "react";
import { Moon, Play, RefreshCw, ShieldCheck, WandSparkles } from "lucide-react";
import { get, useApi } from "../api";
import type { NormalizationDreamCandidate, NormalizationDreamReport, ValidationResult } from "../types";
import { Badge, Empty, ErrorState, Loading, PageHeader, Panel, Stat } from "../ui";

const kindLabels: Record<string, string> = {
  duplicate_field: "Дубли полей",
  duplicate_lookup: "Дубли lookup",
  duplicate_transform: "Дубли transform",
  duplicate_component: "Дубли блоков",
  unused_component: "Блок не используется",
  stale_component: "Component hash",
  component_candidate: "Выделить блок",
  unused_field: "Поле не используется",
  unused_value_set: "ValueSet не используется",
  unused_lookup: "Lookup не используется",
  unused_transform: "Transform не используется",
  stale_parser_release: "Parser release",
  stale_parser_schema: "Parser schema",
  missing_evidence: "Evidence",
  extraction_requirement: "Extraction requirement",
  field_alias_conflict: "Конфликт aliases",
  localization: "Локализация",
};

export default function NormalizationDreamPage() {
  const report = useApi<NormalizationDreamReport>("/api/normalization/dream/report");
  const [proposals, setProposals] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [sent, setSent] = useState<Record<string, number>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [replay, setReplay] = useState<ValidationResult | null>(null);

  async function runReplay() {
    setReplay(await get<ValidationResult>("/api/normalization/dream/replay", { method: "POST" }));
  }

  async function propose(candidate: NormalizationDreamCandidate) {
    setBusy(candidate.candidate_id);
    setErrors((current) => ({ ...current, [candidate.candidate_id]: "" }));
    try {
      const result = await get<{ ok: boolean; text?: string; error?: string }>("/api/normalization/dream/suggest", {
        method: "POST",
        body: JSON.stringify({ candidate_id: candidate.candidate_id }),
      });
      if (!result.ok && !result.text) throw new Error(result.error || "Агент недоступен");
      setProposals((current) => ({ ...current, [candidate.candidate_id]: result.text || "Нет ответа" }));
    } catch (reason) {
      setErrors((current) => ({ ...current, [candidate.candidate_id]: reason instanceof Error ? reason.message : String(reason) }));
    } finally {
      setBusy(null);
    }
  }

  async function sendToParser(candidate: NormalizationDreamCandidate) {
    setBusy(candidate.candidate_id);
    setErrors((current) => ({ ...current, [candidate.candidate_id]: "" }));
    try {
      const result = await get<{ ok: boolean; id?: number; feedback_id?: number; error?: string }>("/api/normalization/dream/send-to-parser", {
        method: "POST",
        body: JSON.stringify({ candidate_id: candidate.candidate_id }),
      });
      const feedbackId = result.feedback_id ?? result.id;
      if (!result.ok || !feedbackId) throw new Error(result.error || "Не удалось передать требование");
      setSent((current) => ({ ...current, [candidate.candidate_id]: feedbackId }));
    } catch (reason) {
      setErrors((current) => ({ ...current, [candidate.candidate_id]: reason instanceof Error ? reason.message : String(reason) }));
    } finally {
      setBusy(null);
    }
  }

  return <>
    <PageHeader
      eyebrow="NORMALIZATION REGISTRY · READ-ONLY CONSOLIDATION"
      title="Normalizer Dream"
      description="Независимая консолидация FieldDefinition, NormalizationComponent, Lookup, Transform и NormalizationProfile. Parser Dream и parser grammar сюда не входят."
      actions={<div className="editor-actions"><button className="button button-secondary" onClick={report.reload}><RefreshCw size={15} /> Обновить анализ</button><button className="button button-secondary" onClick={runReplay}><Play size={15} /> Regression replay</button></div>}
    />
    {replay && <Panel><Badge tone={replay.ok ? "success" : "danger"}>{replay.ok ? "Replay passed" : "Replay failed"}</Badge><span className="description"> Parser Evidence: {replay.evidence}; Normalization Evidence: {replay.normalization_evidence ?? 0}; изменений нет</span></Panel>}
    {report.loading && <Loading label="Анализируем Normalization release…" />}
    {report.error && <ErrorState message={report.error} retry={report.reload} />}
    {report.data && <>
      <div className="stats-grid">
        <Stat label="Normalization release" value={report.data.release} icon={<Moon size={21} />} hint={`Parser release ${report.data.parser_release}`} />
        <Stat label="Кандидаты" value={report.data.summary.candidates} icon={<ShieldCheck size={21} />} hint="Требуют человеческого review" />
        <Stat label="Дубли" value={report.data.summary.duplicates} hint="Fields, components, lookups и transforms" />
        <Stat label="Выделение блоков" value={report.data.summary.component_candidates ?? 0} hint="Общие MappingRule для reuse" />
        <Stat label="Не используются" value={report.data.summary.unused} hint="Потенциальное сокращение" />
        <Stat label="Stale profiles" value={report.data.summary.stale_profiles} hint="Другой parser release" />
        <Stat label="Evidence gaps" value={report.data.summary.missing_evidence} hint="Недоказанные mapped fields" />
      </div>
      <Panel>
        <div className="section-heading"><div><h2>Кандидаты на консолидацию</h2><p>{report.data.note}</p></div><Badge tone="violet">read-only</Badge></div>
        {!report.data.candidates.length && <Empty>Объективных кандидатов не найдено</Empty>}
        {report.data.candidates.map((candidate) => <div className="analysis-row" key={candidate.candidate_id}>
          <div>
            <div className="editor-actions"><Badge tone="violet">{kindLabels[candidate.kind] ?? candidate.kind}</Badge><strong>{candidate.title}</strong><small className="mono">{candidate.candidate_id}</small></div>
            <p><strong className="mono">{candidate.entities.slice(0, 12).join(", ")}{candidate.entities.length > 12 ? ` … ещё ${candidate.entities.length - 12}` : ""}</strong></p>
            <p>{candidate.reason}</p><small>{candidate.action}</small>
            <div className="editor-actions">
              <button className="button button-secondary" disabled={busy !== null} onClick={() => void propose(candidate)}><WandSparkles size={14} /> {busy === candidate.candidate_id ? "Агент проверяет…" : "Предложить решение"}</button>
              {candidate.kind === "extraction_requirement" && candidate.parser_ids.length === 1 && <button className="button button-secondary" disabled={busy !== null || sent[candidate.candidate_id] !== undefined} onClick={() => void sendToParser(candidate)}>{sent[candidate.candidate_id] ? `Передано Parser · #${sent[candidate.candidate_id]}` : "Передать Parser"}</button>}
              {!!candidate.parser_ids.length && <button className="text-button" onClick={() => { window.location.hash = `normalization/${encodeURIComponent(candidate.parser_ids[0])}`; }}>Открыть parser в Normalizer →</button>}
            </div>
            {errors[candidate.candidate_id] && <p className="text-danger">Агент: {errors[candidate.candidate_id]}</p>}
            {proposals[candidate.candidate_id] && <div className="advisor-message advisor-message-advisor"><strong>Предложение normalization-agent · не применено</strong><p>{proposals[candidate.candidate_id]}</p></div>}
          </div>
        </div>)}
      </Panel>
      <Panel className="quality-note"><strong>Независимый lifecycle</strong><p>После review изменения идут только в normalization draft. Публикация требует положительного/negative Evidence, lineage, проверки parser release и replay без модели. Эта страница не применяет изменений.</p></Panel>
    </>}
  </>;
}
