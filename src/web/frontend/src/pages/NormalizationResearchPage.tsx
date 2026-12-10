import { Fragment, useState } from "react";
import { History, RefreshCw } from "lucide-react";
import { get, useApi } from "../api";
import type { NormalizationResearch } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel } from "../ui";

export default function NormalizationResearchPage() {
  const research = useApi<{ items: NormalizationResearch[]; total: number }>("/api/normalization/research?limit=200");
  const [selected, setSelected] = useState<number | null>(null);
  const [detail, setDetail] = useState<NormalizationResearch | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function open(id: number) {
    if (selected === id) {
      setSelected(null);
      setDetail(null);
      return;
    }
    setSelected(id);
    setDetail(null);
    setError(null);
    try {
      setDetail(await get<NormalizationResearch>(`/api/normalization/research/${id}`));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  return <>
    <PageHeader eyebrow="NORMALIZATION KNOWLEDGE" title="Исследования Normalizer" description="Typed Research decisions, state_hash, validation, модельные метрики и ссылки на draft/release. Русская копия не заменяет оригинальный ответ." actions={<button className="button button-secondary" onClick={research.reload}><RefreshCw size={15} /> Обновить</button>} />
    <Panel className="table-panel">
      <div className="section-heading"><div><h2>Research · {research.data?.total ?? 0}</h2><p>Нажмите на строку, чтобы увидеть полный проверенный результат</p></div></div>
      {research.loading && <Loading />}
      {research.error && <ErrorState message={research.error} retry={research.reload} />}
      {research.data?.items.length === 0 && <Empty><History size={18} /> Исследований пока нет</Empty>}
      {!!research.data?.items.length && <div className="table-scroll"><table className="schema-table research-table"><thead><tr><th>ID</th><th>Создан</th><th>Parser</th><th>Статус</th><th>Задача</th><th>Calls</th><th>Tokens</th><th>Release</th></tr></thead><tbody>{research.data.items.map((item) => <Fragment key={item.research_id}><tr className={selected === item.research_id ? "selected-row clickable-row" : "clickable-row"} onClick={() => void open(item.research_id)}><td>#{item.research_id}</td><td className="nowrap">{new Date(item.created_at).toLocaleString("ru-RU")}</td><td className="mono">{item.parser_id}</td><td><Badge tone={item.status === "completed" ? "success" : item.status === "failed" ? "danger" : "info"}>{item.status}</Badge></td><td className="description-cell">{item.task}</td><td>{item.model_metrics.model_calls ?? 0}</td><td>{item.model_metrics.total_tokens ?? 0}</td><td>{item.release ? `R${item.release}` : "—"}</td></tr>{selected === item.research_id && <tr className="expanded-row"><td colSpan={8}><div className="research-report">{!detail && !error && <Loading />}{error && <ErrorState message={error} />}{detail && <ResearchDetail detail={detail} />}</div></td></tr>}</Fragment>)}</tbody></table></div>}
    </Panel>
  </>;
}

function ResearchDetail({ detail }: { detail: NormalizationResearch }) {
  const text = detail.response_ru?.text || detail.response?.text || detail.error || "Текстовый результат отсутствует";
  return <div className="research-report">
    <div className="research-lead"><div><div className="eyebrow">РЕЗУЛЬТАТ</div><p>{text}</p>{detail.response_ru?.text && detail.response?.text && <details><summary>Оригинальный English response</summary><p>{detail.response.text}</p></details>}</div><dl className="research-meta"><div><dt>Решение</dt><dd>{detail.response?.decision ?? "—"}</dd></div><div><dt>State hash</dt><dd className="mono">{detail.response?.state_hash || "—"}</dd></div><div><dt>Draft</dt><dd className="mono">{detail.draft_id || "—"}</dd></div><div><dt>Release</dt><dd>{detail.release ?? "—"}</dd></div></dl></div>
    {!!detail.response?.limitations?.length && <section><h3>Ограничения</h3><ul className="doc-list">{detail.response.limitations.map((item, index) => <li key={index}>{item}</li>)}</ul></section>}
    <section><h3>Полный response и validation</h3><CodeBlock>{JSON.stringify(detail.response ?? {}, null, 2)}</CodeBlock></section>
  </div>;
}
