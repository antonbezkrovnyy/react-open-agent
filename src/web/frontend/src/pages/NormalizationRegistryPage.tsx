import { useEffect, useState } from "react";
import { Boxes, Database, RefreshCw } from "lucide-react";
import { get, useApi } from "../api";
import type { NormalizationEntity } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel, SearchBox } from "../ui";

const kinds = [
  { id: "field", label: "Fields" },
  { id: "value_set", label: "ValueSet" },
  { id: "lookup", label: "Lookup" },
  { id: "transform", label: "Transform" },
  { id: "component", label: "Components" },
  { id: "profile", label: "Profiles" },
];

export default function NormalizationRegistryPage() {
  const [kind, setKind] = useState("field");
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Record<string, unknown> | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const result = useApi<{ ok: boolean; items: NormalizationEntity[]; provider_mode?: string }>(`/api/normalization/entities/${kind}?query=${encodeURIComponent(query)}&mode=${mode}`);

  useEffect(() => {
    setSelected(null);
    setDetail(null);
    setDetailError(null);
  }, [kind]);

  async function inspect(entity: NormalizationEntity) {
    if (selected === entity.id) {
      setSelected(null);
      setDetail(null);
      return;
    }
    setSelected(entity.id);
    setDetail(null);
    setDetailError(null);
    try {
      setDetail(await get<Record<string, unknown>>(`/api/normalization/entities/${kind}/${encodeURIComponent(entity.id)}`));
    } catch (reason) {
      setDetailError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  return <>
    <PageHeader eyebrow="SEMANTIC DEFINITIONS" title="Field Registry" description="Единый каталог typed definitions и parser usage. Поиск работает по английским model descriptions, пользовательский текст остаётся русским." actions={<button className="button button-secondary" onClick={result.reload}><RefreshCw size={15} /> Обновить</button>} />
    <Panel className="filters-panel">
      <div className="tab-list library-view-tabs">{kinds.map((item) => <button key={item.id} className={kind === item.id ? "tab tab-active" : "tab"} onClick={() => setKind(item.id)}>{item.id === "component" ? <Boxes size={14} /> : <Database size={14} />}{item.label}</button>)}</div>
      <div className="filters-row"><SearchBox value={query} onChange={setQuery} placeholder="Имя, alias, описание или значение" /><label className="select-label">Режим<select value={mode} onChange={(event) => setMode(event.target.value)}><option value="hybrid">Hybrid</option><option value="exact">Exact</option><option value="semantic">Semantic</option></select></label><Badge tone="info">{result.data?.items.length ?? 0} · {result.data?.provider_mode ?? mode}</Badge></div>
    </Panel>
    <Panel className="table-panel">
      <div className="section-heading"><div><h2>{kinds.find((item) => item.id === kind)?.label}</h2><p>Нажмите на строку, чтобы загрузить полное определение и references</p></div></div>
      {result.loading && <Loading />}
      {result.error && <ErrorState message={result.error} retry={result.reload} />}
      {result.data?.items.length === 0 && <Empty>Определения не найдены</Empty>}
      {!!result.data?.items.length && <div className="table-scroll"><table className="schema-table"><thead><tr><th>Имя</th><th>Тип / контракт</th><th>Описание</th><th>Parser usage</th><th>Score</th></tr></thead><tbody>{result.data.items.map((entity) => <tr key={entity.id} className={selected === entity.id ? "selected-row clickable-row" : "clickable-row"} onClick={() => void inspect(entity)}><td><strong className="mono">{entity.name ?? entity.id}</strong></td><td><Badge tone="violet">{String(entity.type ?? entity.implementation ?? entity.kind)}</Badge></td><td className="description-cell">{entity.description || "—"}</td><td>{entity.parser_ids.length ? <div className="chip-list">{entity.parser_ids.map((parserId) => <a className="chip" href={`#normalization/${encodeURIComponent(parserId)}`} key={parserId} onClick={(event) => event.stopPropagation()}>{parserId}</a>)}</div> : "—"}</td><td>{entity.score?.toFixed(3) ?? "—"}</td></tr>)}</tbody></table></div>}
    </Panel>
    {selected && <Panel><div className="section-heading"><div><h2 className="mono">{selected}</h2><p>Полное typed определение, Evidence counts и связи с Parser</p></div><Badge tone="info">{kind}</Badge></div>{!detail && !detailError && <Loading label="Загружаем определение…" />}{detailError && <ErrorState message={detailError} />}{detail && <CodeBlock>{JSON.stringify(detail, null, 2)}</CodeBlock>}</Panel>}
  </>;
}
