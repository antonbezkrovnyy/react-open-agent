import { useMemo, useState } from "react";
import { ChevronLeft, ChevronRight, Filter } from "lucide-react";
import { useApi } from "../api";
import type { EventItem, Overview, ParserItem } from "../types";
import { Badge, Empty, ErrorState, formatNumber, Loading, PageHeader, Panel, SearchBox } from "../ui";

type EventPage = {
  total: number;
  offset: number;
  limit: number;
  items: EventItem[];
};

const PAGE_SIZE = 50;

export default function EventsPage({ overview, openEvent }: { overview: Overview; openEvent: (line: number) => void }) {
  const [query, setQuery] = useState("");
  const [submittedQuery, setSubmittedQuery] = useState("");
  const [parserId, setParserId] = useState("");
  const [family, setFamily] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const parsers = useApi<{ items: ParserItem[] }>("/api/parsers");
  const path = `/api/events?offset=${offset}&limit=${PAGE_SIZE}&query=${encodeURIComponent(submittedQuery)}&parser_id=${encodeURIComponent(parserId)}&family=${encodeURIComponent(family)}&status=${encodeURIComponent(status)}`;
  const events = useApi<EventPage>(path);
  const families = useMemo(() => [...new Set(parsers.data?.items.map((item) => item.family) ?? [])].sort(), [parsers.data]);
  const totalPages = Math.max(1, Math.ceil((events.data?.total ?? 0) / PAGE_SIZE));
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;

  function resetOffset() {
    setOffset(0);
  }

  return (
    <>
      <PageHeader
        eyebrow={`${formatNumber(overview.evidence_total)} ПРИМЕРОВ ИЗ ОПУБЛИКОВАННЫХ ПАРСЕРОВ`}
        title="Примеры (Evidence)"
        description="Положительные и отрицательные примеры из опубликованных ParserDefinition. Нажмите на строку, чтобы увидеть поля и исходную RAW."
      />
      <Panel className="filters-panel">
        <div className="filters-row">
          <SearchBox value={query} onChange={setQuery} onSubmit={() => { setSubmittedQuery(query); resetOffset(); }} placeholder="IP, hostname, код, действие или любой текст" />
          <label className="select-label"><Filter size={16} /><select value={family} onChange={(event) => { setFamily(event.target.value); resetOffset(); }}><option value="">Все семейства</option>{families.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
          <label className="select-label"><select value={parserId} onChange={(event) => { setParserId(event.target.value); resetOffset(); }}><option value="">Все парсеры</option>{parsers.data?.items.map((item) => <option key={item.parser_id} value={item.parser_id}>{item.title}</option>)}</select></label>
          <label className="select-label"><select value={status} onChange={(event) => { setStatus(event.target.value); resetOffset(); }}><option value="">Все примеры</option><option value="positive">Положительные</option><option value="negative">Отрицательные</option></select></label>
          <button className="button button-primary" onClick={() => { setSubmittedQuery(query); resetOffset(); }}>Найти</button>
          {(submittedQuery || parserId || family || status) && <button className="button button-secondary" onClick={() => { setQuery(""); setSubmittedQuery(""); setParserId(""); setFamily(""); setStatus(""); setOffset(0); }}>Сбросить</button>}
        </div>
      </Panel>
      <Panel className="table-panel">
        <div className="section-heading">
          <div><h2>{formatNumber(events.data?.total ?? 0)} примеров</h2><p>{submittedQuery ? `Фильтр: «${submittedQuery}»` : "Порядок определений в активном релизе"}</p></div>
        </div>
        {events.loading && <Loading />}
        {events.error && <ErrorState message={events.error} retry={events.reload} />}
        {events.data?.items.length === 0 && <Empty>По этим фильтрам примеров нет</Empty>}
        {!!events.data?.items.length && (
          <div className="table-scroll">
            <table className="events-table">
              <thead><tr><th>Исходная строка</th><th>Тип</th><th>Парсер</th></tr></thead>
              <tbody>
                {events.data.items.map((event) => (
                  <tr key={event.line} onClick={() => openEvent(event.line)} tabIndex={0} onKeyDown={(key) => { if (key.key === "Enter") openEvent(event.line); }}>
                    <td><div className="event-title"><strong className="mono evidence-preview">{event.raw ?? "Откройте пример, чтобы увидеть RAW"}</strong><span>Пример {event.line}</span></div></td>
                    <td><Badge tone={event.status === "positive" ? "success" : "neutral"}>{event.status === "positive" ? "положительный" : "отрицательный"}</Badge></td>
                    <td><span className="parser-link">{event.parser_id}</span><span className="field-description">{event.title}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="pagination">
          <span>Страница {currentPage} из {totalPages}</span>
          <div className="pagination-buttons">
            <button className="button button-secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}><ChevronLeft size={16} /> Назад</button>
            <button className="button button-secondary" disabled={offset + PAGE_SIZE >= (events.data?.total ?? 0)} onClick={() => setOffset(offset + PAGE_SIZE)}>Вперёд <ChevronRight size={16} /></button>
          </div>
        </div>
      </Panel>
    </>
  );
}
