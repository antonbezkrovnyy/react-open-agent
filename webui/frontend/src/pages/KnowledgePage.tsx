import { Fragment, useState } from "react";
import { BookOpen, MessageSquareWarning } from "lucide-react";
import { get, useApi } from "../api";
import type { FeedbackItem, ResearchDetail, ResearchSummary } from "../types";
import { Badge, Empty, ErrorState, Loading, PageHeader, Panel } from "../ui";

const decisionLabels: Record<string, string> = {
  new_branch: "новая ветка",
  extend: "расширение",
  reuse: "повторное использование",
  unknown: "неизвестно",
};

const confidenceLabels: Record<string, string> = {
  observed: "наблюдаемое",
  inferred: "предполагаемое",
  hypothesis: "гипотеза",
  unknown: "неизвестно",
};

function ResearchReport({ detail }: { detail: ResearchDetail }) {
  const report = detail.report;
  if (!report) return <Empty>Отчёт не содержит структурированных данных</Empty>;
  return (
    <div className="research-report">
      <div className="research-lead">
        <div><div className="eyebrow">СУТЬ СОБЫТИЯ</div><p>{report.essence}</p></div>
        <dl className="research-meta">
          <div><dt>Решение</dt><dd>{decisionLabels[detail.response.decision] ?? detail.response.decision}</dd></div>
          <div><dt>Парсер</dt><dd className="mono">{detail.response.parser_id ?? "—"}</dd></div>
          <div><dt>Обоснование</dt><dd>{detail.response.reason}</dd></div>
        </dl>
      </div>

      <section>
        <h3>Структура исходной строки</h3>
        <div className="table-scroll"><table className="schema-table"><thead><tr><th>Путь</th><th>Формат</th><th>Преобразование</th><th>Уверенность</th></tr></thead><tbody>
          {report.structure.map((node) => <tr key={node.path}><td className="mono">{node.path}</td><td>{node.format}</td><td>{node.transform ?? "—"}</td><td><Badge tone={node.confidence === "observed" ? "success" : "neutral"}>{confidenceLabels[node.confidence] ?? node.confidence}</Badge></td></tr>)}
        </tbody></table></div>
      </section>

      <section>
        <h3>Схема результата · {report.record_schema.length} полей</h3>
        <div className="table-scroll"><table className="schema-table"><thead><tr><th>Поле</th><th>Источник</th><th>Тип</th><th>Обязательность</th><th>Назначение</th></tr></thead><tbody>
          {report.record_schema.map((field) => <tr key={field.name}><td><strong>{field.name}</strong><span className="field-description">{field.description}</span></td><td className="mono">{field.source}</td><td>{field.type}</td><td><Badge tone={field.required ? "info" : "neutral"}>{field.required ? "обязательное" : "необязательное"}</Badge></td><td>{field.role}</td></tr>)}
        </tbody></table></div>
      </section>

      <div className="research-columns">
        <section><h3>Стратегия разбора</h3><ol className="doc-list">{report.strategy.map((item, index) => <li key={index}>{item}</li>)}</ol></section>
        <section><h3>Особенности формата</h3>{report.format_features.length ? <div className="research-notes">{report.format_features.map((feature, index) => <div key={index}><strong>{feature.property}</strong><p>{feature.implication}</p><Badge tone="neutral">{confidenceLabels[feature.confidence] ?? feature.confidence}</Badge></div>)}</div> : <p className="description">Дополнительные особенности не указаны.</p>}</section>
      </div>

      {!!report.pitfalls.length && <section><h3>Подводные случаи</h3><div className="table-scroll"><table className="schema-table"><thead><tr><th>Случай</th><th>Что может пойти не так</th><th>Как предотвратить</th></tr></thead><tbody>{report.pitfalls.map((pitfall) => <tr key={pitfall.name}><td><strong>{pitfall.name}</strong></td><td>{pitfall.mechanism}</td><td>{pitfall.remediation}</td></tr>)}</tbody></table></div></section>}

      {!!report.uncertainties.length && <section><h3>Неопределённости</h3><div className="research-notes">{report.uncertainties.map((item, index) => <div key={index}><Badge tone="neutral">{confidenceLabels[item.confidence] ?? item.confidence}</Badge><p>{item.claim}</p>{item.field && <span className="mono">Поле: {item.field}</span>}{item.required_context && <p><strong>Нужен контекст:</strong> {item.required_context}</p>}</div>)}</div></section>}
    </div>
  );
}

export default function KnowledgePage() {
  const [tab, setTab] = useState<"research" | "feedback">("research");
  const research = useApi<{ items: ResearchSummary[] }>("/api/research");
  const feedback = useApi<{ items: FeedbackItem[] }>("/api/feedback");
  const [selected, setSelected] = useState<number | null>(null);
  const [detail, setDetail] = useState<ResearchDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  async function openResearch(id: number) {
    if (selected === id) {
      setSelected(null);
      setDetail(null);
      return;
    }
    setSelected(id);
    setDetail(null);
    setDetailLoading(true);
    setDetailError(null);
    try {
      setDetail(await get<ResearchDetail>(`/api/research/${id}`));
    } catch (reason) {
      setDetailError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setDetailLoading(false);
    }
  }

  return (
    <>
      <PageHeader
        eyebrow="ЗНАНИЕ О ФОРМАТАХ"
        title="Исследования и обратная связь"
        description="Интерпретация RAW, решения о структуре парсера, схема полей, риски и неопределённости — в читаемом виде."
        actions={<div className="tab-list"><button className={tab === "research" ? "tab tab-active" : "tab"} onClick={() => setTab("research")}><BookOpen size={15} /> Исследования</button><button className={tab === "feedback" ? "tab tab-active" : "tab"} onClick={() => setTab("feedback")}><MessageSquareWarning size={15} /> Обратная связь</button></div>}
      />
      {tab === "research" && (
        <Panel className="table-panel">
          <div className="section-heading"><div><h2>Отчёты · {research.data?.items.length ?? 0}</h2><p>Нажмите на строку, чтобы раскрыть полный отчёт</p></div></div>
          {research.loading && <Loading />}
          {research.error && <ErrorState message={research.error} retry={research.reload} />}
          {research.data?.items.length === 0 && <Empty />}
          {!!research.data?.items.length && (
            <div className="table-scroll"><table className="schema-table research-table"><thead><tr><th>ID</th><th>Создан</th><th>Парсер</th><th>Решение</th><th>Суть</th><th>Структура</th><th>Поля</th><th>Неясности</th></tr></thead><tbody>
              {research.data.items.map((item) => (
                <Fragment key={item.id}>
                  <tr className={selected === item.id ? "selected-row clickable-row" : "clickable-row"} onClick={() => openResearch(item.id)}>
                    <td>#{item.id}</td>
                    <td className="nowrap">{new Date(item.created_at).toLocaleString("ru-RU")}</td>
                    <td className="mono">{item.parser_id ?? "—"}</td>
                    <td><Badge tone="info">{decisionLabels[item.decision] ?? item.decision}</Badge></td>
                    <td className="description-cell">{item.log_description || item.essence}</td>
                    <td>{item.structure_count}</td><td>{item.schema_count}</td><td>{item.uncertainties.length}</td>
                  </tr>
                  {selected === item.id && <tr className="expanded-row"><td colSpan={8}>
                    {detailLoading && <Loading label="Загружаем отчёт…" />}
                    {detailError && <ErrorState message={detailError} />}
                    {detail && <ResearchReport detail={detail} />}
                  </td></tr>}
                </Fragment>
              ))}
            </tbody></table></div>
          )}
        </Panel>
      )}
      {tab === "feedback" && (
        <Panel className="table-panel">
          <div className="section-heading"><div><h2>Замечания модели · {feedback.data?.items.length ?? 0}</h2><p>Ограничения инструментов и способ их устранения</p></div></div>
          {feedback.loading && <Loading />}
          {feedback.error && <ErrorState message={feedback.error} retry={feedback.reload} />}
          {feedback.data?.items.length === 0 && <Empty />}
          {!!feedback.data?.items.length && <div className="table-scroll"><table className="schema-table"><thead><tr><th>ID</th><th>Категория</th><th>Суть</th><th>Статус</th><th>Доказательства и решение</th></tr></thead><tbody>
            {feedback.data.items.map((item) => <tr key={item.id}><td>#{item.id}</td><td>{item.category}</td><td><strong>{item.summary}</strong>{item.blocking && <span className="field-description text-danger">Блокировало работу</span>}</td><td><Badge tone={item.status === "resolved" ? "success" : "info"}>{item.status === "resolved" ? "решено" : "открыто"}</Badge></td><td><details><summary>Подробности · {item.evidence.length}</summary>{!!item.evidence.length && <ul className="doc-list">{item.evidence.map((evidence, index) => <li key={index}>{evidence}</li>)}</ul>}{item.resolution && <div className="resolution"><strong>Решение</strong><p>{item.resolution}</p></div>}</details></td></tr>)}
          </tbody></table></div>}
        </Panel>
      )}
    </>
  );
}
