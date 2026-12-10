import { Play } from "lucide-react";
import type { PreviewResult } from "../../types";
import { Badge, CodeBlock, Loading, Panel } from "../../ui";

export function PreviewPanel({ raw, onRawChange, busy, canExecuteComponent, canExecuteParser, onExecute, stale, preview, previewRaw, previewCodec, previewMatched }: {
  raw: string;
  onRawChange: (value: string) => void;
  busy: boolean;
  canExecuteComponent: boolean;
  canExecuteParser: boolean;
  onExecute: (target: "component" | "parser") => void;
  stale: boolean;
  preview: PreviewResult | null;
  previewRaw: string;
  previewCodec: string;
  previewMatched: string;
}) {
  return <aside className="constructor-preview">
    <Panel>
      <div className="section-heading"><div><h2>Живое выполнение</h2><p>Без draft и записи в БД</p></div><Badge tone="info">preview</Badge></div>
      <label className="form-field">Строка для теста<textarea className="code-input" rows={9} value={raw} onChange={(event) => onRawChange(event.target.value)} placeholder="Вставьте RAW или вариант формата" /></label>
      <div className="editor-actions"><button className="button button-primary" disabled={busy || !canExecuteComponent} onClick={() => onExecute("component")}><Play size={15} /> Выбранный компонент</button><button className="button button-secondary" disabled={busy || !canExecuteParser} onClick={() => onExecute("parser")}><Play size={15} /> Весь parser</button></div>
      {busy && <Loading label="Выполняем без сохранения…" />}
      {stale && <Badge tone="danger">RAW или parser изменились — выполните снова</Badge>}
      {preview?.result && <div className="preview-result"><Badge tone={preview.result.ok ? "success" : "danger"}>{preview.result.ok ? "Совпало" : preview.result.error ?? "Не совпало"}</Badge>{previewRaw && <><h3>{previewCodec === "text" ? "Результат на исходной строке" : "Результат на тексте после codec"}</h3><div className="raw-preview"><mark>{previewRaw.slice(0, previewMatched.length)}</mark><span>{previewRaw.slice(previewMatched.length)}</span></div><div className="raw-preview-legend"><span><i className="raw-preview-covered" />Разобрано</span><span><i className="raw-preview-remaining" />Осталось</span></div></>}<h3>Captures</h3><CodeBlock>{JSON.stringify(preview.result.captures ?? {}, null, 2)}</CodeBlock>{!!preview.result.failing_path?.length && <div className="quality-note"><strong>Место сбоя</strong><p>{preview.result.failing_path.join(" → ")}</p></div>}</div>}
    </Panel>
  </aside>;
}
