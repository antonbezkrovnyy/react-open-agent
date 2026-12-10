import { useState } from "react";
import { Play, X } from "lucide-react";
import { get } from "../api";
import type { ExecuteResult } from "../types";
import { Badge, CodeBlock, ErrorState, Loading } from "../ui";
import { useFocusTrap } from "../useFocusTrap";

type DispatchResult = ExecuteResult & {
  status: "parsed" | "rejected";
  dispatch_status: "covered" | "unknown" | "ambiguous";
  raw: string;
  result?: { parser_id: string; captures: Record<string, string>; residual: string };
  diagnosis?: { parser_id: string; error: string; failed_layer?: string; trace?: unknown[] };
  matches?: { parser_id: string }[];
};

export default function RawDialog({ close, createParser }: { close: () => void; createParser: (raw: string) => void }) {
  const trapRef = useFocusTrap<HTMLElement>(true, close);
  const [raw, setRaw] = useState("");
  const [result, setResult] = useState<DispatchResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function execute() {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setResult(await get<DispatchResult>("/api/execute", { method: "POST", body: JSON.stringify({ raw }) }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="drawer-overlay" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) close(); }}>
      <section ref={trapRef} tabIndex={-1} className="modal modal-wide" role="dialog" aria-modal="true" aria-label="Проверка произвольной строки">
        <div className="drawer-header">
          <div><div className="eyebrow">ПРОВЕРКА СТРОКИ</div><h2>Запуск произвольного лога</h2></div>
          <button className="icon-button" onClick={close} aria-label="Закрыть"><X size={20} /></button>
        </div>
        <div className="modal-body">
          <label className="form-field" htmlFor="raw-playground">Вставьте одну строку лога
            <textarea id="raw-playground" className="code-input" rows={7} value={raw} onChange={(event) => setRaw(event.target.value)} placeholder="<132>Feb 12 2023 13:00:30 ..." autoFocus />
          </label>
          <div className="editor-actions">
            <button className="button button-primary" disabled={busy || !raw.trim()} onClick={execute}><Play size={16} /> Выполнить</button>
            <button className="button button-secondary" onClick={close}>Закрыть</button>
          </div>
          {busy && <Loading label="Проверяем строку…" />}
          {error && <ErrorState message={error} />}
          {result && (
            <div className="raw-result">
              <div className="summary-badges">
                <Badge tone={result.status === "parsed" ? "success" : "danger"}>{result.status}</Badge>
                <Badge tone={result.dispatch_status === "covered" ? "success" : result.dispatch_status === "ambiguous" ? "danger" : "neutral"}>{result.dispatch_status}</Badge>
                {result.result?.parser_id && <Badge tone="info">{result.result.parser_id}</Badge>}
              </div>
              {result.result && <><h3>Поля</h3><CodeBlock>{JSON.stringify(result.result.captures, null, 2)}</CodeBlock><h3>Остаток</h3><CodeBlock>{result.result.residual || "Пусто"}</CodeBlock></>}
              {result.dispatch_status === "unknown" && (
                <div className="quality-note">
                  <strong>Parser не найден</strong>
                  <p>{result.error}</p>
                  <button className="button button-primary" onClick={() => createParser(raw)}>Создать parser на основе строки</button>
                </div>
              )}
              {result.dispatch_status === "ambiguous" && <div className="quality-note"><strong>Найдено несколько parsers</strong><CodeBlock>{JSON.stringify(result.matches, null, 2)}</CodeBlock></div>}
              {result.diagnosis && <details><summary>Диагностика</summary><CodeBlock>{JSON.stringify(result.diagnosis, null, 2)}</CodeBlock></details>}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
