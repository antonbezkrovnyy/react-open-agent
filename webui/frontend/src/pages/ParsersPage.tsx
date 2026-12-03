import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronRight, FileText, Pencil } from "lucide-react";
import { useApi } from "../api";
import type { ParserItem } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel, SearchBox, sourceLabel } from "../ui";

function parserMatches(parser: ParserItem, query: string) {
  const text = `${parser.parser_id} ${parser.family} ${parser.description} ${parser.required_fields.join(" ")} ${parser.record_schema.map((field) => field.name).join(" ")}`.toLowerCase();
  return text.includes(query);
}

export default function ParsersPage({ openEditor }: { openEditor: (parserId?: string) => void }) {
  const parsers = useApi<{ items: ParserItem[] }>("/api/parsers");
  const [query, setQuery] = useState("");
  const [closedFamilies, setClosedFamilies] = useState<Set<string>>(new Set());
  const [expandedParser, setExpandedParser] = useState<string | null>(() => window.location.hash.startsWith("#parsers/") ? decodeURIComponent(window.location.hash.slice("#parsers/".length)) : null);
  const routedParser = useRef(expandedParser);
  const normalizedQuery = query.trim().toLowerCase();
  const families = useMemo(() => {
    const groups = new Map<string, ParserItem[]>();
    for (const parser of parsers.data?.items ?? []) {
      if (normalizedQuery && !parserMatches(parser, normalizedQuery) && !parser.family.toLowerCase().includes(normalizedQuery)) continue;
      groups.set(parser.family, [...(groups.get(parser.family) ?? []), parser]);
    }
    return [...groups.entries()].sort(([left], [right]) => left.localeCompare(right));
  }, [parsers.data, normalizedQuery]);

  useEffect(() => {
    if (!routedParser.current || !parsers.data) return;
    document.getElementById(`parser-${routedParser.current}`)?.scrollIntoView({ block: "center" });
    routedParser.current = null;
  }, [parsers.data]);

  function toggleFamily(family: string) {
    setClosedFamilies((current) => {
      const next = new Set(current);
      if (next.has(family)) next.delete(family); else next.add(family);
      return next;
    });
  }

  return (
    <>
      <PageHeader
        eyebrow="СЕМЕЙСТВА И ОПРЕДЕЛЕНИЯ"
        title="Парсеры"
        description="Дерево Family → ParserDefinition → Layer. Раскройте парсер, чтобы увидеть слои, схему полей и примеры."
        actions={<button className="button button-primary" onClick={() => openEditor()}>Новый парсер</button>}
      />
      <Panel className="filters-panel"><div className="filters-row"><SearchBox value={query} onChange={setQuery} placeholder="Семейство, parser_id или поле" /><Badge tone="info">{parsers.data?.items.length ?? 0} парсеров · {families.length} семейств</Badge></div></Panel>
      {parsers.loading && <Loading />}
      {parsers.error && <ErrorState message={parsers.error} retry={parsers.reload} />}
      {!families.length && !parsers.loading && <Empty />}
      <div className="parser-tree">
        {families.map(([family, items]) => {
          const familyOpen = normalizedQuery.length > 0 || !closedFamilies.has(family);
          return (
            <Panel className="parser-family" key={family}>
              <button className="parser-family-toggle" onClick={() => toggleFamily(family)} aria-expanded={familyOpen}>
                {familyOpen ? <ChevronDown size={18} /> : <ChevronRight size={18} />}
                <span><strong>{family}</strong><small>Семейство</small></span>
                <Badge tone="neutral">{items.length} {items.length === 1 ? "парсер" : "парсеров"}</Badge>
              </button>
              {familyOpen && <div className="parser-family-children">
                {items.map((parser) => {
                  const expanded = expandedParser === parser.parser_id;
                  return (
                    <div className="parser-tree-node" id={`parser-${parser.parser_id}`} key={parser.parser_id}>
                      <div className="parser-tree-row">
                        <button className="parser-tree-toggle" onClick={() => setExpandedParser(expanded ? null : parser.parser_id)} aria-expanded={expanded}>
                          {expanded ? <ChevronDown size={17} /> : <ChevronRight size={17} />}
                          <span className="parser-tree-name"><strong className="mono">{parser.parser_id}</strong><small>{parser.description || "Описание не задано"}</small></span>
                          <span className="parser-tree-metrics">{parser.layers.length} {parser.layers.length === 1 ? "слой" : "слоя"} · {parser.record_schema.length} полей · {parser.required_fields.length} обязательных</span>
                          <span className="parser-tree-evidence"><span className="parser-evidence-label">Примеры:</span><Badge tone="success">{parser.evidence.length} положительных</Badge><Badge tone="neutral">{parser.negative_evidence.length} отрицательных</Badge></span>
                        </button>
                        <button className="icon-button parser-edit-button" onClick={() => openEditor(parser.parser_id)} aria-label={`Редактировать ${parser.parser_id}`} title="Редактировать"><Pencil size={16} /></button>
                      </div>
                      {expanded && <div className="parser-tree-details">
                        {!!parser.applicability.length && <div className="parser-applicability"><strong>Условия применения</strong><div className="chip-list">{parser.applicability.map((condition, index) => <span className="chip" key={index}>{condition.field}{condition.equals ? ` = ${condition.equals}` : condition.one_of ? ` in ${condition.one_of.join("/")}` : ` present=${condition.present}`}</span>)}</div></div>}
                        <div className="parser-layer-tree">
                          <div className="parser-detail-caption">Слои разбора</div>
                          {parser.layers.map((layer) => <div className="parser-layer-row" key={layer.id}><span className="tree-leaf-dot" /><strong className="mono">{layer.id}</strong><Badge tone="info">{layer.kind}</Badge><Badge tone="neutral">{layer.mode}</Badge><span className="mono">{sourceLabel(layer.source)}</span><span>→</span><strong className="mono">{layer.composite ?? layer.codec}</strong></div>)}
                        </div>
                        <details className="parser-detail-section"><summary><FileText size={14} /> Схема результата · {parser.record_schema.length} полей</summary><div className="table-scroll"><table className="schema-table"><thead><tr><th>Поле</th><th>Тип</th><th>Категория</th><th>Обязательность</th><th>Источник</th></tr></thead><tbody>{parser.record_schema.map((field) => <tr key={field.name}><td><strong>{field.name}</strong><span className="field-description">{field.description}</span></td><td>{field.type}</td><td>{field.category === "dynamic" ? "динамическая" : "статическая"}</td><td><Badge tone={field.required ? "info" : "neutral"}>{field.required ? "обязательное" : "необязательное"}</Badge></td><td className="mono">{field.source}</td></tr>)}</tbody></table></div></details>
                        <details className="parser-detail-section"><summary>Пример положительного Evidence</summary><CodeBlock>{parser.example ?? "Нет положительных примеров"}</CodeBlock></details>
                      </div>}
                    </div>
                  );
                })}
              </div>}
            </Panel>
          );
        })}
      </div>
    </>
  );
}
