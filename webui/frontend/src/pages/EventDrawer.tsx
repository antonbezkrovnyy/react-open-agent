import { useEffect } from "react";
import { X } from "lucide-react";
import { useApi } from "../api";
import type { EventDetail } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, Panel, sourceLabel } from "../ui";

export default function EventDrawer({ line, close }: { line: number; close: () => void }) {
  const event = useApi<EventDetail>(`/api/events/${line}`);
  useEffect(() => {
    const listener = (key: KeyboardEvent) => { if (key.key === "Escape") close(); };
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  }, [close]);

  const detail = event.data;
  const schema = new Map(detail?.parser.record_schema.map((field) => [field.name, field]));
  const captureNames = Object.keys(detail?.captures ?? {}).sort();

  return (
    <div className="drawer-overlay" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) close(); }}>
      <aside className="event-drawer" role="dialog" aria-modal="true" aria-label={detail ? `Пример для ${detail.parser_id}` : "Карточка примера"}>
        <div className="drawer-header">
          <div><div className="eyebrow">EVIDENCE · ПРИМЕР {line}</div><h2 className="mono">{detail?.parser_id ?? "Карточка примера"}</h2></div>
          <button className="icon-button" onClick={close} aria-label="Закрыть"><X size={21} /></button>
        </div>
        {event.loading && <Loading />}
        {event.error && <ErrorState message={event.error} retry={event.reload} />}
        {!detail && !event.loading && !event.error && <Empty />}
        {detail && (
          <div className="drawer-body">
            <Panel className="event-summary">
              <div className="summary-badges">
                <Badge tone={detail.status === "positive" ? "success" : "neutral"}>{detail.status === "positive" ? "Положительный пример" : "Отрицательный пример"}</Badge>
                <Badge tone="info">{detail.parser.family}</Badge>
              </div>
              <p className="description evidence-expectation">{detail.status === "positive" ? "Парсер должен полностью разобрать эту строку и вернуть перечисленные ниже поля." : "Парсер не должен принимать эту строку. Ожидаемых полей у отрицательного примера нет."}</p>
            </Panel>
            <Panel>
              <div className="section-heading"><div><h2>Исходная строка</h2><p>Неизменяемый RAW из Evidence</p></div></div>
              <CodeBlock>{detail.raw}</CodeBlock>
            </Panel>
            <Panel>
              <div className="section-heading"><div><h2>Ожидаемые поля · {captureNames.length}</h2><p>Значения заданы автором примера, а не получены повторным выполнением</p></div></div>
              {!captureNames.length && <Empty>Для этого примера captures не заданы</Empty>}
              {!!captureNames.length && <div className="table-scroll"><table className="schema-table evidence-fields-table"><thead><tr><th>Поле</th><th>Ожидаемое значение</th><th>Тип</th><th>Обязательность</th></tr></thead><tbody>
                {captureNames.map((name) => {
                  const field = schema.get(name);
                  return <tr key={name}><td><strong className="mono">{name}</strong>{field?.description && <span className="field-description">{field.description}</span>}</td><td><code className="evidence-value">{detail.captures[name]}</code></td><td>{field?.type ?? "не описан"}</td><td><Badge tone={field?.required ? "info" : "neutral"}>{field?.required ? "обязательное" : field ? "необязательное" : "вне схемы"}</Badge></td></tr>;
                })}
              </tbody></table></div>}
            </Panel>
            <Panel>
              <details>
                <summary>Определение парсера и слои</summary>
                <p className="description parser-definition-description">{detail.parser.description}</p>
                <div className="layers-list">{detail.parser.layers.map((layer) => <div className="layer-item" key={layer.id}><strong>{layer.id}</strong><span>{layer.kind} · {layer.mode}</span><span>{sourceLabel(layer.source)} → {layer.composite ?? layer.codec}</span></div>)}</div>
              </details>
            </Panel>
          </div>
        )}
      </aside>
    </div>
  );
}
