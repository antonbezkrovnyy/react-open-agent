import { useEffect, useState } from "react";
import { Play, WandSparkles } from "lucide-react";
import { get } from "../api";
import type { NormalizationPreview, NormalizationSuggestion, NormalizationWork } from "../types";
import { Badge, CodeBlock, Empty, Panel } from "../ui";

export default function NormalizationPanel({ parserId, raw, work, onWork, onPreview }: {
  parserId: string;
  raw: string;
  work: NormalizationWork;
  onWork: (work: NormalizationWork) => void;
  onPreview?: (preview: NormalizationPreview) => void;
}) {
  const [referenceTime, setReferenceTime] = useState("");
  const [timezone, setTimezone] = useState("");
  const [preview, setPreview] = useState<NormalizationPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const workKey = JSON.stringify(work);
  const context = {
    ...(referenceTime.trim() ? { reference_time: referenceTime.trim() } : {}),
    ...(timezone.trim() ? { timezone: timezone.trim() } : {}),
  };

  useEffect(() => {
    let current = true;
    setBusy(true);
    setError(null);
    get<NormalizationPreview>("/api/normalization/preview", {
      method: "POST",
      body: JSON.stringify({ ...work, parsers: [], raw, parser_id: parserId, context }),
    }).then((result) => {
      if (current) {
        setPreview(result);
        onPreview?.(result);
      }
    }).catch((reason) => {
      if (current) setError(reason instanceof Error ? reason.message : String(reason));
    }).finally(() => {
      if (current) setBusy(false);
    });
    return () => { current = false; };
  }, [parserId, raw, workKey, referenceTime, timezone]);

  async function suggest() {
    setBusy(true);
    setError(null);
    setNotice("");
    try {
      const result = await get<NormalizationSuggestion>("/api/normalization/suggest", {
        method: "POST",
        body: JSON.stringify({
          message: "Предложи normalization mapping для текущего RAW. Сначала reuse FieldDefinition; докажи каждое поле Evidence и lineage. Не сохраняй и не публикуй.",
          raw,
          parser_id: parserId,
          work,
          context,
        }),
      });
      if (!result.ok && !result.work) throw new Error(result.error || result.text || "Агент не смог предложить маппинг");
      if (result.work) onWork({
        normalization_fields: result.work.normalization_fields,
        value_sets: result.work.value_sets,
        lookups: result.work.lookups,
        transforms: result.work.transforms,
        normalization_components: result.work.normalization_components,
        normalization_profiles: result.work.normalization_profiles,
      });
      if (result.preview) {
        setPreview(result.preview);
        onPreview?.(result.preview);
      }
      const metrics = result.model_metrics;
      setNotice(`${result.text ?? "Локальный маппинг обновлён"}${metrics ? ` Model calls: ${metrics.model_calls}; tokens: ${metrics.total_tokens}.` : ""}`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  const lineage = new Map((preview?.lineage ?? []).map((item) => [item.field, item]));
  return <Panel className="normalization-panel">
    <div className="section-heading"><div><h2>Нормализация</h2><p>Отдельный слой поверх parser: grammar и captures не изменяются</p></div><Badge tone="violet">Parser → Normalizer</Badge></div>
    <div className="form-grid normalization-context">
      <label className="form-field">reference_time (с offset)<input value={referenceTime} onChange={(event) => setReferenceTime(event.target.value)} placeholder="2026-12-04T12:00:00+03:00" /></label>
      <label className="form-field">timezone<input value={timezone} onChange={(event) => setTimezone(event.target.value)} placeholder="Europe/Moscow" /></label>
    </div>
    <p className="description normalization-context-hint">Контекст нужен только context-dependent transforms. Текущее время не подставляется.</p>
    <div className="editor-actions"><button className="button button-secondary" disabled={busy || !raw} onClick={() => void suggest()}><WandSparkles size={15} /> {busy ? "Проверяем…" : "Предложить маппинг"}</button></div>
    {error && <div className="error-summary" role="alert">{error}</div>}
    {notice && <div className="insert-notice" role="status">{notice}</div>}
    {preview && <>
      {!preview.ok && preview.errors.includes("normalization_profile_not_found") ? <Empty>Профиль нормализации ещё не создан. Можно запросить предложение у отдельного агента.</Empty> : <>
        {!!preview.errors.length && <div className="validation-result"><Badge tone="danger">{preview.errors.length} ошибок</Badge><ul>{preview.errors.map((item) => <li key={item} className="mono">{item}</li>)}</ul></div>}
        <h3>Captures</h3><CodeBlock>{JSON.stringify(preview.captures, null, 2)}</CodeBlock>
        <h3>Normalized fields · {Object.keys(preview.normalized).length}</h3>
        {!Object.keys(preview.normalized).length && <Empty>Нет нормализованных значений</Empty>}
        <div className="normalized-fields">{Object.entries(preview.normalized).map(([name, value]) => {
          const definition = preview.fields[name];
          const source = lineage.get(name);
          return <details className="normalized-field" key={name} open>
            <summary><strong className="mono">{name}</strong><Badge tone="info">{definition?.type ?? "unknown"}</Badge><Badge tone="violet">{source?.source_kind ?? "unknown"}</Badge></summary>
            <div className="normalized-value mono">{typeof value === "string" ? value : JSON.stringify(value)}</div>
            <p>{definition?.description ?? "Описание отсутствует"}</p>
            <dl className="normalization-lineage">
              <div><dt>Источник</dt><dd className="mono">{JSON.stringify(definition?.source ?? source?.source_values ?? null)}</dd></div>
              <div><dt>Rule</dt><dd className="mono">{source?.rule ?? "—"}</dd></div>
              <div><dt>Типизация</dt><dd className="mono">{source ? `${source.input_type} → ${source.output_type} · ${source.coercion}` : "—"}</dd></div>
              {source?.component && <div><dt>Component</dt><dd className="mono">{source.component} · {source.component_instance}</dd></div>}
              {source?.transform && <div><dt>Transform</dt><dd className="mono">{source.transform}</dd></div>}
              {source?.lookup && <div><dt>Lookup</dt><dd className="mono">{source.lookup}</dd></div>}
              <div><dt>Lineage</dt><dd><CodeBlock>{JSON.stringify(source ?? null, null, 2)}</CodeBlock></dd></div>
            </dl>
          </details>;
        })}</div>
        <h3>Неиспользованные captures · {Object.keys(preview.unused_captures).length}</h3>
        <CodeBlock>{JSON.stringify(preview.unused_captures, null, 2)}</CodeBlock>
      </>}
    </>}
    {!preview && !error && <Empty><Play size={14} /> Выполняется normalization preview</Empty>}
  </Panel>;
}
