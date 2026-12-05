import { useState } from "react";
import { useApi } from "../api";
import type { FieldDefinition, NormalizationComponent } from "../types";
import { Badge, Empty, ErrorState, Loading, PageHeader, Panel, SearchBox } from "../ui";

export default function FieldsPage() {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState("hybrid");
  const fields = useApi<{ mode: string; items: FieldDefinition[] }>(`/api/normalization/fields?query=${encodeURIComponent(query)}&mode=${mode}`);
  const components = useApi<{ mode: string; items: NormalizationComponent[] }>(`/api/normalization/components?query=${encodeURIComponent(query)}&mode=${mode}`);
  return <>
    <PageHeader eyebrow="NORMALIZATION REGISTRY" title="Поля и блоки нормализации" description="FieldDefinition и NormalizationComponent переиспользуются независимо. Это не глобальная обязательная схема." />
    <Panel className="filters-panel"><div className="filters-row"><SearchBox value={query} onChange={setQuery} placeholder="Имя, alias, описание, input или пример" /><label className="select-label">Поиск<select value={mode} onChange={(event) => setMode(event.target.value)}><option value="hybrid">hybrid</option><option value="exact">exact</option><option value="semantic">semantic</option></select></label></div></Panel>
    {(fields.loading || components.loading) && <Loading />}
    {fields.error && <ErrorState message={fields.error} retry={fields.reload} />}
    {components.error && <ErrorState message={components.error} retry={components.reload} />}
    {fields.data && <Panel className="table-panel"><div className="section-heading"><div><h2>FieldDefinition · {fields.data.items.length}</h2><p>Usage показывает NormalizationProfile, в которых поле реально используется</p></div></div>
      {!fields.data.items.length && <Empty>Поля не найдены</Empty>}
      {!!fields.data.items.length && <div className="table-scroll"><table className="schema-table component-usage-table"><thead><tr><th>Имя</th><th>Описание</th><th>Тип</th><th>Usage</th><th>Aliases / ValueSet</th></tr></thead><tbody>{fields.data.items.map((field) => <tr key={field.name}>
        <td><strong className="mono">{field.name}</strong><span className="field-description">{field.examples.map((item) => JSON.stringify(item)).join(", ") || "Без примеров"}</span></td>
        <td className="description-cell">{field.description}</td>
        <td><Badge tone="info">{field.type}</Badge></td>
        <td>{field.parser_ids?.length ? <div className="chip-list">{field.parser_ids.map((parserId) => <button className="usage-link" key={parserId} onClick={() => { window.location.hash = `normalization/${encodeURIComponent(parserId)}`; }}>{parserId}<span>Открыть →</span></button>)}</div> : <span className="description">Не используется</span>}</td>
        <td><div className="chip-list">{field.aliases.map((alias) => <span className="chip" key={alias}>{alias}</span>)}{field.value_set && <Badge tone="violet">{field.value_set}</Badge>}</div></td>
      </tr>)}</tbody></table></div>}
    </Panel>}
    {components.data && <Panel className="table-panel"><div className="section-heading"><div><h2>NormalizationComponent · {components.data.items.length}</h2><p>Абстрактные inputs и MappingRule templates подключаются к captures через ComponentBinding</p></div></div>
      {!components.data.items.length && <Empty>Блоки не найдены</Empty>}
      {!!components.data.items.length && <div className="table-scroll"><table className="schema-table component-usage-table"><thead><tr><th>Блок</th><th>Inputs</th><th>Normalized fields</th><th>Hash</th><th>Usage</th></tr></thead><tbody>{components.data.items.map((component) => <tr key={component.name}>
        <td><strong className="mono">{component.name}</strong><span className="field-description">{component.description}</span></td>
        <td><div className="chip-list">{component.inputs.map((input) => <span className="chip" key={input.name}>{input.name}: {input.type}</span>)}</div></td>
        <td className="mono">{component.rules.map((rule) => String(rule.field)).join(", ")}</td>
        <td className="mono">{component.component_hash.slice(0, 12)}</td>
        <td>{component.parser_ids?.length ? <div className="chip-list">{component.parser_ids.map((parserId) => <button className="usage-link" key={parserId} onClick={() => { window.location.hash = `normalization/${encodeURIComponent(parserId)}`; }}>{parserId}<span>Открыть →</span></button>)}</div> : <span className="description">Не используется</span>}</td>
      </tr>)}</tbody></table></div>}
    </Panel>}
  </>;
}
