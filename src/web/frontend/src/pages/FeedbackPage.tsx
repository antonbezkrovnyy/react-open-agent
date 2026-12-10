import { useState } from "react";
import { CheckCircle2, MessageSquareWarning, RefreshCw } from "lucide-react";
import { get, useApi } from "../api";
import type { FeedbackItem } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel, SearchBox } from "../ui";

export default function FeedbackPage({ agent, standalone = false }: { agent: "parser" | "normalization"; standalone?: boolean }) {
  const [status, setStatus] = useState("open");
  const [direction, setDirection] = useState("all");
  const [category, setCategory] = useState("");
  const [query, setQuery] = useState("");
  const [resolution, setResolution] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState<number | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const targetAgent = direction === "incoming" ? agent : "";
  const ownOnly = direction === "own";
  const apiRoot = standalone ? "/api/normalization/feedback" : "/api/feedback";
  const path = standalone
    ? `${apiRoot}?target_agent=${targetAgent}&own_only=${ownOnly}&status=${status === "all" ? "" : status}&category=${encodeURIComponent(category)}&query=${encodeURIComponent(query)}`
    : `${apiRoot}?agent=${agent}&target_agent=${targetAgent}&own_only=${ownOnly}&status=${status === "all" ? "" : status}&category=${encodeURIComponent(category)}&query=${encodeURIComponent(query)}`;
  const feedback = useApi<{ items: FeedbackItem[]; total: number; categories: string[] }>(path);
  const title = agent === "parser" ? "Parser Feedback" : "Normalizer Feedback";

  async function resolve(item: FeedbackItem) {
    const text = (resolution[item.id] ?? "").trim();
    if (!text) {
      setActionError("Перед закрытием укажите, что именно изменено или почему сигнал не требует изменений.");
      return;
    }
    setBusy(item.id);
    setActionError(null);
    try {
      const result = await get<{ ok: boolean; error?: string }>(`${apiRoot}/${item.id}/resolve`, {
        method: "POST",
        body: JSON.stringify({ resolution: text }),
      });
      if (!result.ok) throw new Error(result.error || "Не удалось закрыть сигнал");
      setResolution((current) => ({ ...current, [item.id]: "" }));
      feedback.reload();
    } catch (reason) {
      setActionError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(null);
    }
  }

  return <>
    <PageHeader
      eyebrow={agent === "parser" ? "PARSER AGENT" : "NORMALIZATION AGENT"}
      title={title}
      description="Обоснованные просьбы агента к разработчику: ограничения tools, Context и Evidence. Сигнал не меняет код автоматически; решение принимает человек."
      actions={<button className="button button-secondary" onClick={feedback.reload}><RefreshCw size={15} /> Обновить</button>}
    />
    <Panel className="filters-panel"><div className="filters-row">
      <SearchBox value={query} onChange={setQuery} placeholder="Поиск по обоснованию и Evidence" />
      <label className="select-label">Статус<select value={status} onChange={(event) => setStatus(event.target.value)}><option value="open">Открытые</option><option value="resolved">Решённые</option><option value="all">Все</option></select></label>
      <label className="select-label">Направление<select value={direction} onChange={(event) => setDirection(event.target.value)}><option value="all">Все сигналы</option><option value="own">Только собственные</option><option value="incoming">{agent === "parser" ? "От Normalizer" : "Адресованные Normalizer"}</option></select></label>
      <label className="select-label">Категория<select value={category} onChange={(event) => setCategory(event.target.value)}><option value="">Все категории</option>{feedback.data?.categories.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
    </div></Panel>
    {actionError && <div className="error-summary" role="alert">{actionError}</div>}
    {feedback.loading && <Loading label="Загружаем сигналы агента…" />}
    {feedback.error && <ErrorState message={feedback.error} retry={feedback.reload} />}
    {feedback.data && <Panel>
      <div className="section-heading"><div><h2>Сигналы · {feedback.data.total}</h2><p>Категории свободные; повторные сигналы дедуплицируются по agent, category и summary</p></div><Badge tone={agent === "parser" ? "info" : "violet"}>{agent}</Badge></div>
      {!feedback.data.items.length && <Empty>Нет сигналов по текущему фильтру</Empty>}
      <div className="feedback-list">{feedback.data.items.map((item) => <article className="feedback-card" key={item.id}>
        <div className="feedback-card-header"><div><div className="editor-actions"><Badge tone="neutral">#{item.id}</Badge><Badge tone="violet">{item.category}</Badge>{item.target_agent && <Badge tone="info">{item.agent} → {item.target_agent}</Badge>}{item.blocking && <Badge tone="danger">блокирует</Badge>}<Badge tone={item.status === "resolved" ? "success" : "info"}>{item.status}</Badge></div><h3>{item.summary}</h3></div><small>×{item.occurrences} · {new Date(item.updated_at).toLocaleString("ru-RU")}</small></div>
        {typeof item.details.parser_id === "string" && <button className="text-button" onClick={() => { window.location.hash = `${item.target_agent === "parser" ? "editor" : "normalization"}/${encodeURIComponent(String(item.details.parser_id))}`; }}>Открыть {String(item.details.parser_id)} →</button>}
        {item.proposed_contract && <div className="feedback-contract"><strong>Минимальный предлагаемый контракт</strong><p>{item.proposed_contract}</p></div>}
        <details><summary>Evidence · {item.evidence.length}</summary>{!!item.evidence.length && <ul className="doc-list">{item.evidence.map((value, index) => <li key={index}><code>{value}</code></li>)}</ul>}</details>
        {!!Object.keys(item.details).length && <details><summary>Структурированный контекст</summary><CodeBlock>{JSON.stringify(item.details, null, 2)}</CodeBlock></details>}
        {item.resolution && <div className="resolution"><strong>Решение</strong><p>{item.resolution}</p></div>}
        {item.status === "open" && <div className="feedback-resolution"><label className="form-field">Решение человека<textarea rows={2} value={resolution[item.id] ?? ""} onChange={(event) => setResolution((current) => ({ ...current, [item.id]: event.target.value }))} placeholder="Что изменено, либо accepted_no_change с обоснованием" /></label><button className="button button-secondary" disabled={busy !== null} onClick={() => void resolve(item)}><CheckCircle2 size={14} /> {busy === item.id ? "Сохраняем…" : "Закрыть с resolution"}</button></div>}
      </article>)}</div>
    </Panel>}
    {!feedback.data?.items.length && !feedback.loading && <div className="feedback-empty-icon"><MessageSquareWarning size={20} /></div>}
  </>;
}
