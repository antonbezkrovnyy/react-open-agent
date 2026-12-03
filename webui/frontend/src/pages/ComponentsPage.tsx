import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { useApi } from "../api";
import type { ComponentItem, ParserItem, RegistryTree, TreeNode } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel, SearchBox } from "../ui";

type ComponentTab = "composites" | "atoms" | "literals";
type Usage = { composites: Set<string>; parsers: Set<string> };

const kindLabels = { family: "Семейство", parser: "Парсер", layer: "Слой", composite: "Композит", atom: "Атом", literal: "Литерал" };
const tabLabels: Record<ComponentTab, string> = { composites: "Композиты", atoms: "Атомы", literals: "Литералы" };
const tabKinds: Record<ComponentTab, ComponentItem["kind"]> = { composites: "composite", atoms: "atom", literals: "literal" };

function route(): { tab: ComponentTab; selected: string | null } {
  const match = window.location.hash.match(/^#components\/(composites|atoms|literals)(?:\/(.*))?$/);
  return { tab: (match?.[1] as ComponentTab | undefined) ?? "composites", selected: match?.[2] ? decodeURIComponent(match[2]) : null };
}

function go(tab: ComponentTab, name?: string) {
  window.location.hash = `components/${tab}${name ? `/${encodeURIComponent(name)}` : ""}`;
}

function matches(node: TreeNode, query: string): boolean {
  if (!query) return true;
  return `${node.name} ${node.description ?? ""}`.toLowerCase().includes(query) || node.children.some((child) => matches(child, query));
}

function formatCount(value: number, one: string, few: string, many: string) {
  const mod100 = value % 100;
  const mod10 = value % 10;
  const word = mod100 >= 11 && mod100 <= 14 ? many : mod10 === 1 ? one : mod10 >= 2 && mod10 <= 4 ? few : many;
  return `${value} ${word}`;
}

function descendantStats(node: TreeNode) {
  const names = { composite: new Set<string>(), atom: new Set<string>(), literal: new Set<string>() };
  function visit(current: TreeNode) {
    for (const child of current.children) {
      if (child.kind in names) names[child.kind as keyof typeof names].add(child.name);
      visit(child);
    }
  }
  visit(node);
  return { composites: names.composite.size, atoms: names.atom.size, literals: names.literal.size };
}

function ComponentDefinition({ component, initiallyOpen = false }: { component: ComponentItem; initiallyOpen?: boolean }) {
  return (
    <details className="component-tree-definition" open={initiallyOpen} onClick={(event) => event.stopPropagation()}>
      <summary>Определение и примеры</summary>
      <div className="component-definition-body">
        {component.values && <><h4>Значения</h4><CodeBlock>{component.values.join(" | ")}</CodeBlock></>}
        {component.pattern && <><h4>Регулярное выражение</h4><CodeBlock>{component.pattern}</CodeBlock></>}
        {Object.keys(component.dependencies).length > 0 && <><h4>Зависимости</h4><div className="chip-list">{Object.keys(component.dependencies).map((name) => <span className="chip" key={name}>{name}</span>)}</div></>}
        <div className="examples-grid">
          <div><h4>Положительные примеры · {component.positive_examples.length}</h4><ul>{component.positive_examples.map((example, index) => <li key={index}><code>{example}</code></li>)}</ul></div>
          <div><h4>Отрицательные примеры · {component.negative_examples.length}</h4><ul>{component.negative_examples.map((example, index) => <li key={index}><code>{example}</code></li>)}</ul></div>
        </div>
      </div>
    </details>
  );
}

function ComponentNode({ node, depth, query, expanded, expandVersion, definitions, selected }: {
  node: TreeNode;
  depth: number;
  query: string;
  expanded: boolean;
  expandVersion: number;
  definitions: Map<string, ComponentItem>;
  selected: string | null;
}) {
  const [open, setOpen] = useState(depth < 1);
  const mounted = useRef(false);
  useEffect(() => {
    if (mounted.current) setOpen(expanded);
    else mounted.current = true;
  }, [expanded, expandVersion]);
  if (!matches(node, query)) return null;
  const ownMatch = query.length > 0 && `${node.name} ${node.description ?? ""}`.toLowerCase().includes(query);
  const childQuery = ownMatch ? "" : query;
  const hasChildren = node.children.length > 0;
  const effectiveOpen = query ? true : open;
  const definition = definitions.get(node.name);
  const stats = descendantStats(node);
  return (
    <div className={`component-tree-node component-tree-${node.kind}`}>
      <div className={selected === node.name ? "component-tree-row component-tree-selected" : "component-tree-row"}>
        <button className={hasChildren ? "component-tree-toggle" : "component-tree-toggle component-tree-leaf"} onClick={() => hasChildren && setOpen((current) => !current)} aria-expanded={hasChildren ? effectiveOpen : undefined}>
          {hasChildren ? effectiveOpen ? <ChevronDown size={17} /> : <ChevronRight size={17} /> : <span className="tree-leaf-dot" />}
          <Badge tone={node.kind === "literal" ? "success" : node.kind === "atom" ? "info" : "violet"}>{kindLabels[node.kind]}</Badge>
          <strong className="mono">{node.name}</strong>
          {node.syntax && <Badge tone="neutral">{node.syntax}</Badge>}
          {node.shared && <Badge tone="neutral">повторное использование</Badge>}
          {hasChildren && <span className="component-children-count">{formatCount(node.children.length, "прямая зависимость", "прямые зависимости", "прямых зависимостей")} · {formatCount(stats.composites, "композит", "композита", "композитов")} / {formatCount(stats.atoms, "атом", "атома", "атомов")} / {formatCount(stats.literals, "литерал", "литерала", "литералов")} всего</span>}
        </button>
      </div>
      {node.description && <p className="component-tree-description">{node.description}</p>}
      {definition && <ComponentDefinition component={definition} />}
      {effectiveOpen && hasChildren && <div className="component-tree-children">{node.children.map((child, index) => <ComponentNode key={`${child.kind}-${child.name}-${index}`} node={child} depth={depth + 1} query={childQuery} expanded={expanded} expandVersion={expandVersion} definitions={definitions} selected={selected} />)}</div>}
    </div>
  );
}

function buildUsage(components: ComponentItem[], parsers: ParserItem[]) {
  const definitions = new Map(components.map((item) => [item.name, item]));
  const parents = new Map<string, Set<string>>();
  for (const composite of components.filter((item) => item.kind === "composite")) {
    for (const dependency of Object.keys(composite.dependencies)) {
      if (!parents.has(dependency)) parents.set(dependency, new Set());
      parents.get(dependency)!.add(composite.name);
    }
  }
  const usage = new Map<string, Usage>();
  for (const component of components) {
    const composites = new Set<string>();
    const pending = [...(parents.get(component.name) ?? [])];
    while (pending.length) {
      const name = pending.pop()!;
      if (composites.has(name)) continue;
      composites.add(name);
      pending.push(...(parents.get(name) ?? []));
    }
    usage.set(component.name, { composites, parsers: new Set() });
  }
  for (const parser of parsers) {
    const reachable = new Set<string>();
    function visit(name: string) {
      if (reachable.has(name)) return;
      reachable.add(name);
      for (const dependency of Object.keys(definitions.get(name)?.dependencies ?? {})) visit(dependency);
    }
    for (const layer of parser.layers) if (layer.composite) visit(layer.composite);
    for (const name of reachable) usage.get(name)?.parsers.add(parser.parser_id);
  }
  return usage;
}

export default function ComponentsPage() {
  const tree = useApi<RegistryTree>("/api/tree");
  const components = useApi<{ total: number; items: ComponentItem[] }>("/api/components");
  const parsers = useApi<{ items: ParserItem[] }>("/api/parsers");
  const [tab, setTab] = useState<ComponentTab>(() => route().tab);
  const [selected, setSelected] = useState<string | null>(() => route().selected);
  const [expandedComponent, setExpandedComponent] = useState<string | null>(() => route().selected);
  const [query, setQuery] = useState(() => route().selected ?? "");
  const [expanded, setExpanded] = useState(false);
  const [expandVersion, setExpandVersion] = useState(0);
  const items = useMemo(() => components.data?.items ?? [], [components.data]);
  const definitions = useMemo(() => new Map(items.map((item) => [item.name, item])), [items]);
  const usage = useMemo(() => buildUsage(items, parsers.data?.items ?? []), [items, parsers.data]);
  const roots = tree.data?.components ?? [];
  const normalizedQuery = query.trim().toLowerCase();
  const visibleRoots = roots.filter((node) => matches(node, normalizedQuery));
  const listItems = items.filter((item) => item.kind === tabKinds[tab] && `${item.name} ${item.description}`.toLowerCase().includes(normalizedQuery));
  const counts = useMemo(() => ({
    composites: items.filter((item) => item.kind === "composite").length,
    atoms: items.filter((item) => item.kind === "atom").length,
    literals: items.filter((item) => item.kind === "literal").length,
  }), [items]);

  useEffect(() => {
    const listener = () => {
      const next = route();
      setTab(next.tab);
      setSelected(next.selected);
      setExpandedComponent(next.selected);
      setQuery(next.selected ?? "");
    };
    window.addEventListener("hashchange", listener);
    return () => window.removeEventListener("hashchange", listener);
  }, []);

  function setAll(value: boolean) {
    setExpanded(value);
    setExpandVersion((version) => version + 1);
  }

  return (
    <>
      <PageHeader
        eyebrow="СОСТАВ И ИСПОЛЬЗОВАНИЕ"
        title="Компоненты"
        description="Иерархия композитов, определения атомов и литералов, а также композиты и парсеры, в которых каждый компонент участвует."
        actions={<div className="tab-list">{(Object.keys(tabLabels) as ComponentTab[]).map((item) => <button key={item} className={tab === item ? "tab tab-active" : "tab"} onClick={() => go(item)}>{tabLabels[item]} · {counts[item]}</button>)}</div>}
      />
      <Panel className="filters-panel"><div className="filters-row"><SearchBox value={query} onChange={setQuery} placeholder={`Поиск: ${tabLabels[tab].toLowerCase()}`} />{tab === "composites" && <><button className="button button-secondary" onClick={() => setAll(true)}>Развернуть всё</button><button className="button button-secondary" onClick={() => setAll(false)}>Свернуть всё</button></>}{tab !== "composites" && <Badge tone="neutral">Учитываются прямые и вложенные зависимости</Badge>}</div></Panel>
      {(tree.loading || components.loading || parsers.loading) && <Loading />}
      {tree.error && <ErrorState message={tree.error} retry={tree.reload} />}
      {components.error && <ErrorState message={components.error} retry={components.reload} />}
      {parsers.error && <ErrorState message={parsers.error} retry={parsers.reload} />}
      {tab === "composites" && <>
        {!visibleRoots.length && !tree.loading && <Empty>По этому запросу компонентов нет</Empty>}
        {!!visibleRoots.length && <Panel className="tree-panel component-tree-panel">{visibleRoots.map((node) => <ComponentNode key={node.name} node={node} depth={0} query={normalizedQuery} expanded={expanded} expandVersion={expandVersion} definitions={definitions} selected={selected} />)}</Panel>}
      </>}
      {tab !== "composites" && <Panel className="table-panel">
        <div className="section-heading"><div><h2>{tabLabels[tab]} · {listItems.length}</h2><p>Нажмите на строку, чтобы увидеть определение и все места использования</p></div></div>
        {!listItems.length && !components.loading && <Empty />}
        {!!listItems.length && <div className="table-scroll"><table className="schema-table component-usage-table"><thead><tr><th>Имя</th><th>Описание</th><th>Композиты</th><th>Парсеры</th><th>Примеры</th></tr></thead><tbody>
          {listItems.map((item) => {
            const itemUsage = usage.get(item.name) ?? { composites: new Set<string>(), parsers: new Set<string>() };
            const expandedRow = expandedComponent === item.name;
            return <Fragment key={item.name}>
              <tr className={expandedRow ? "selected-row clickable-row" : "clickable-row"} onClick={() => setExpandedComponent(expandedRow ? null : item.name)}>
                <td><strong className="mono">{item.name}</strong></td>
                <td className="description-cell">{item.description}</td>
                <td><Badge tone="violet">{itemUsage.composites.size}</Badge></td>
                <td><Badge tone="info">{itemUsage.parsers.size}</Badge></td>
                <td>{item.positive_examples.length} положительных · {item.negative_examples.length} отрицательных</td>
              </tr>
              {expandedRow && <tr className="expanded-row"><td colSpan={5}><div className="component-usage-details">
                <ComponentDefinition component={item} initiallyOpen />
                <section className="usage-section"><h3>Используется в композитах · {itemUsage.composites.size}</h3>{!itemUsage.composites.size && <p className="description">Не используется ни в одном композите активного релиза.</p>}<div className="usage-links">{[...itemUsage.composites].sort().map((name) => <button className="usage-link" key={name} onClick={() => go("composites", name)}>{name}<span>Открыть дерево →</span></button>)}</div></section>
                <section className="usage-section"><h3>Используется в парсерах · {itemUsage.parsers.size}</h3>{!itemUsage.parsers.size && <p className="description">Не используется ни в одном ParserDefinition активного релиза.</p>}<div className="usage-links">{[...itemUsage.parsers].sort().map((name) => <button className="usage-link" key={name} onClick={() => { window.location.hash = `parsers/${encodeURIComponent(name)}`; }}>{name}<span>Открыть парсер →</span></button>)}</div></section>
              </div></td></tr>}
            </Fragment>;
          })}
        </tbody></table></div>}
      </Panel>}
    </>
  );
}
