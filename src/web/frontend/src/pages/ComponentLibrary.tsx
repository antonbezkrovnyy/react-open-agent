import { useRef, useState } from "react";
import { List, ListTree, Plus, Search, WandSparkles } from "lucide-react";
import { get, useApi } from "../api";
import type { AnalysisResult, ComponentItem, ComponentSearchItem, RegistryTree, TreeNode } from "../types";
import { Badge, Empty, ErrorState, Loading, Panel, SearchBox } from "../ui";
import EntityText from "./EntityText";

type Props = {
  raw: string;
  codec: string;
  path: string;
  onInsertByName: (name: string) => void;
  onFamily: (family: string, description: string) => void;
  onCreate: (kind: "literal" | "atom" | "composite", name: string) => void;
};

function treeMatches(node: TreeNode, query: string): boolean {
  return !query || `${node.name} ${node.description ?? ""}`.toLowerCase().includes(query) || node.children.some((child) => treeMatches(child, query));
}

function LibraryTreeNode({ node, onInsert }: { node: TreeNode; onInsert: (name: string) => void }) {
  return <details className="library-tree-node">
    <summary><Badge tone={node.kind === "literal" ? "success" : node.kind === "atom" ? "info" : "violet"}>{node.kind}</Badge><span className="mono">{node.name}</span>{!!node.children.length && <small>{node.children.length} зависимости</small>}</summary>
    {node.description && <p>{node.description}</p>}
    <button className="text-button" onClick={() => onInsert(node.name)}><Plus size={13} /> Добавить</button>
    {!!node.children.length && <div className="library-tree-children">{node.children.map((child, index) => <LibraryTreeNode key={`${child.kind}-${child.name}-${index}`} node={child} onInsert={onInsert} />)}</div>}
  </details>;
}

export default function ComponentLibrary({ raw, codec, path, onInsertByName, onFamily, onCreate }: Props) {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [items, setItems] = useState<ComponentSearchItem[]>([]);
  const [providerMode, setProviderMode] = useState("");
  const [analysis, setAnalysis] = useState<AnalysisResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [advisorLoading, setAdvisorLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const searchSequence = useRef(0);
  const [view, setView] = useState<"search" | "list" | "tree">("search");
  const catalog = useApi<{ total: number; items: ComponentItem[] }>("/api/components");
  const tree = useApi<RegistryTree>("/api/tree");
  const normalizedQuery = query.trim().toLowerCase();
  const catalogItems = (catalog.data?.items ?? []).filter((item) => !normalizedQuery || JSON.stringify(item).toLowerCase().includes(normalizedQuery));
  const treeRoots = (tree.data?.components ?? []).filter((node) => treeMatches(node, normalizedQuery));

  async function search() {
    if (!query.trim()) return;
    const sequence = ++searchSequence.current;
    setLoading(true);
    setError(null);
    try {
      const result = await get<{ items: ComponentSearchItem[]; provider_mode?: string }>("/api/workbench/search", { method: "POST", body: JSON.stringify({ query, mode }) });
      if (sequence !== searchSequence.current) return;
      setItems(result.items);
      setProviderMode(result.provider_mode ?? "");
    } catch (reason) {
      if (sequence === searchSequence.current) setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (sequence === searchSequence.current) setLoading(false);
    }
  }

  async function analyze() {
    if (!raw.trim()) return;
    setLoading(true);
    setError(null);
    try {
      setAnalysis(await get<AnalysisResult>("/api/workbench/analyze", { method: "POST", body: JSON.stringify({ raw, codec: codec === "text" ? null : codec, path, include_advisor: false }) }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setLoading(false);
    }
  }

  async function consult() {
    if (!analysis || analysis.input_error) return;
    setAdvisorLoading(true);
    setError(null);
    try {
      const response = await get<{ text?: string; error?: string }>("/api/advisor/chat", {
        method: "POST",
        body: JSON.stringify({
          message: "Проанализируй RAW для построения parser. Укажи похожие Family/parsers, что можно переиспользовать и что нужно подтвердить документацией.",
          raw: analysis.input,
          work: {},
        }),
      });
      setAnalysis((current) => current ? { ...current, advisor: response.text, advisor_error: response.error } : current);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setAdvisorLoading(false);
    }
  }

  return (
    <div className="workbench-library">
      <Panel>
        <div className="section-heading"><div><h2>Библиотека</h2><p>Ищите по смыслу или просто просматривайте список и дерево</p></div></div>
        <div className="tab-list library-view-tabs">
          <button className={view === "search" ? "tab tab-active" : "tab"} onClick={() => setView("search")}><Search size={13} /> Поиск</button>
          <button className={view === "list" ? "tab tab-active" : "tab"} onClick={() => setView("list")}><List size={13} /> Список · {catalog.data?.total ?? "…"}</button>
          <button className={view === "tree" ? "tab tab-active" : "tab"} onClick={() => setView("tree")}><ListTree size={13} /> Дерево</button>
        </div>
        <SearchBox value={query} onChange={setQuery} onSubmit={view === "search" ? search : undefined} placeholder={view === "search" ? "Имя, смысл, regex или значение" : "Фильтр по имени, описанию или содержимому"} />
        <div className="library-search-actions">
          {view === "search" && <><select value={mode} onChange={(event) => setMode(event.target.value)} aria-label="Режим поиска"><option value="hybrid">Гибридный</option><option value="exact">Точный</option><option value="semantic">Семантический</option></select><button className="button button-secondary" disabled={!query.trim()} onClick={search}><Search size={15} /> Найти</button></>}
          <button className="button button-primary" disabled={!raw.trim()} onClick={analyze}><WandSparkles size={15} /> Проанализировать</button>
        </div>
        {loading && view === "search" && <Loading label="Ищем подходящие сущности…" />}
        {error && <ErrorState message={error} />}
        {view === "search" && providerMode.startsWith("lexical_fallback") && <p className="description" role="status">Семантический provider недоступен ({providerMode.replace("lexical_fallback:", "")}). Показаны точные и лексические совпадения.</p>}
        {view === "search" && !!items.length && <div className="library-results">{items.map((item) => <div className="library-result" key={`${item.kind}-${item.name}`}>
          <div><Badge tone={item.kind === "literal" ? "success" : item.kind === "atom" ? "info" : "violet"}>{item.kind}</Badge><strong className="mono">{item.name}</strong></div>
          <p>{item.description}</p>
          <div className="library-result-meta">{item.match} · {item.parsers_count} parsers · {item.composites_count} composites</div>
          <div className="library-result-actions"><button className="text-button" onClick={() => onInsertByName(item.name)}><Plus size={13} /> Добавить</button></div>
        </div>)}</div>}
        {view === "search" && !loading && query && !items.length && <div className="library-empty"><Empty>Совпадений пока нет</Empty><p className="description">Не расширяйте ядро при случайном поиске. Если сущности действительно нет, создайте её с этим именем:</p><div className="editor-actions"><button className="button button-secondary" onClick={() => onCreate("literal", query)}><Plus size={13} /> Literal</button><button className="button button-secondary" onClick={() => onCreate("atom", query)}><Plus size={13} /> Atom</button><button className="button button-primary" onClick={() => onCreate("composite", query)}><Plus size={13} /> Composite</button></div></div>}
        {view === "list" && <div className="library-results">
          {catalog.loading && <Loading label="Загружаем список компонентов…" />}
          {catalog.error && <ErrorState message={catalog.error} retry={catalog.reload} />}
          <p className="description">Показано {catalogItems.length} из {catalog.data?.total ?? 0}. Фильтр работает локально по всему определению.</p>
          {catalogItems.map((item) => <div className="library-result" key={`${item.kind}-${item.name}`}><div><Badge tone={item.kind === "literal" ? "success" : item.kind === "atom" ? "info" : "violet"}>{item.kind}</Badge><strong className="mono">{item.name}</strong></div><p>{item.description}</p><div className="library-result-meta">{item.positive_examples.length} положительных · {item.negative_examples.length} отрицательных</div><button className="text-button" onClick={() => onInsertByName(item.name)}><Plus size={13} /> Добавить</button></div>)}
        </div>}
        {view === "tree" && <div className="library-results library-tree">
          {tree.loading && <Loading label="Загружаем дерево…" />}
          {tree.error && <ErrorState message={tree.error} retry={tree.reload} />}
          {!treeRoots.length && !tree.loading && <Empty>По этому фильтру компонентов нет</Empty>}
          {treeRoots.map((node) => <LibraryTreeNode key={node.name} node={node} onInsert={onInsertByName} />)}
        </div>}
      </Panel>
      {analysis && <Panel>
        <div className="section-heading"><div><h2>Анализ строки</h2><p>{analysis.recommendation}</p></div></div>
        {codec !== "text" && !analysis.input_error && <p className="description">Анализируется текст после {codec.toUpperCase()} по пути {path}: <code>{analysis.input}</code></p>}
        {analysis.input_error && <ErrorState message={`Не удалось извлечь вход для анализа: ${analysis.input_error}`} />}
        {!analysis.input_error && !analysis.advisor && <button className="button button-secondary" disabled={advisorLoading} onClick={consult}><WandSparkles size={15} /> {advisorLoading ? "Консультант анализирует…" : "Спросить консультанта"}</button>}
        {analysis.advisor && <details className="advisor-analysis"><summary>Заключение консультанта</summary><EntityText text={analysis.advisor} onInsert={onInsertByName} /></details>}
        {analysis.advisor_error && <p className="description">Консультант недоступен: {analysis.advisor_error}</p>}
        <h3>Похожие семейства</h3>
        {!analysis.families.length && <p className="description">Похожих Family не найдено.</p>}
        {analysis.families.map((family) => <div className="analysis-row" key={family.name}><div><strong>{family.name}</strong><p>{family.description}</p><small>{family.parsers_count} parsers · score {family.score}</small></div><button className="text-button" onClick={() => onFamily(family.name, family.description)}>Использовать</button></div>)}
        <h3>Похожие парсеры</h3>
        {!analysis.parsers.length && <p className="description">Похожих ParserDefinition не найдено.</p>}
        {analysis.parsers.map((parser) => <div className="analysis-row" key={parser.parser_id}><div><strong className="mono">{parser.parser_id}</strong><p>{parser.description}</p><small>{parser.family} · score {parser.score}</small></div></div>)}
        <h3>Уже найдено внутри RAW · {analysis.components.length}</h3>
        {!analysis.components.length && <p className="description">Существующие композиты не совпали с содержимым строки.</p>}
        {analysis.components.map((item) => <div className="probe-result probe-result-useful" key={item.name}><div><strong className="mono">{item.name}</strong><Badge tone="neutral">{item.syntax}</Badge></div><code>{item.matched}</code><small>span {item.span[0]}…{item.span[1]} · {Object.keys(item.captures).length} captures</small>{!!item.related_parser_ids?.length && <small>Связан: {item.related_parser_ids.join(", ")}</small>}<button className="text-button" onClick={() => onInsertByName(item.name)}><Plus size={13} /> Вставить в Composite</button></div>)}
        {!!analysis.other_components?.length && <details className="other-probes"><summary>Другие совпадения · {analysis.other_components.length}</summary><p className="description">Они не связаны с наиболее похожими ParserDefinition; проверяйте смысл перед использованием.</p>{analysis.other_components.map((item) => <div className="probe-result" key={item.name}><strong className="mono">{item.name}</strong><code>{item.matched}</code><small>span {item.span[0]}…{item.span[1]}</small><button className="text-button" onClick={() => onInsertByName(item.name)}>Вставить с осторожностью</button></div>)}</details>}
        {!analysis.probe_complete && <p className="description">Probe остановлен по deadline; список может быть неполным.</p>}
      </Panel>}
    </div>
  );
}
