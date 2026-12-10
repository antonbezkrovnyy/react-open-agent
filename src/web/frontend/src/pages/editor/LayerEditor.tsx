import { Plus, Trash2 } from "lucide-react";
import type { ComponentItem, Layer } from "../../types";
import { Badge, Empty, Panel } from "../../ui";
import { CodecParamValue } from "./CodecParamValue";

export function LayerEditor({ layers, composites, rootComposite, onAdd, onUpdate, onRemove }: {
  layers: Layer[];
  composites: ComponentItem[];
  rootComposite: string;
  onAdd: (kind: Layer["kind"]) => void;
  onUpdate: (index: number, patch: Partial<Layer>) => void;
  onRemove: (index: number) => void;
}) {
  return <Panel>
    <div className="section-heading"><div><h2>Layer DAG</h2><p>Root читает $raw; следующие Layers читают fields предыдущего слоя через layer + path</p></div><div className="editor-actions"><button className="button button-secondary" onClick={() => onAdd("pattern")}><Plus size={14} /> Pattern Layer</button><button className="button button-secondary" onClick={() => onAdd("codec")}><Plus size={14} /> Codec Layer</button></div></div>
    {!layers.length && <Empty>Добавьте pattern или codec Layer</Empty>}
    <div className="layer-editor-list">{layers.map((layer, index) => <details className="layer-editor" key={`${index}-${layer.id}`} open={index === 0}>
      <summary><span className="mono">{layer.id}</span><Badge tone={layer.kind === "pattern" ? "info" : "violet"}>{layer.kind}</Badge><Badge tone="neutral">{layer.mode}</Badge><span className="mono">{typeof layer.source === "string" ? layer.source : `${layer.source.layer}${layer.source.path}`}</span></summary>
      <div className="form-grid layer-editor-fields">
        <label className="form-field">Layer ID<input value={layer.id} onChange={(event) => onUpdate(index, { id: event.target.value })} /></label>
        <label className="form-field">Тип<select value={layer.kind} onChange={(event) => { const kind = event.target.value as Layer["kind"]; onUpdate(index, { kind, composite: kind === "pattern" ? rootComposite || null : null, codec: kind === "codec" ? "json" : null }); }}><option value="pattern">pattern</option><option value="codec">codec</option></select></label>
        <label className="form-field">Mode<select value={layer.mode} onChange={(event) => onUpdate(index, { mode: event.target.value as Layer["mode"] })}><option value="fullmatch">fullmatch</option><option value="probe">probe</option></select></label>
        {layer.kind === "pattern" ? <label className="form-field">Composite<select value={layer.composite ?? ""} onChange={(event) => onUpdate(index, { composite: event.target.value })}><option value="">Выберите Composite</option>{composites.map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}</select></label> : <label className="form-field">Codec<select value={layer.codec ?? "json"} onChange={(event) => onUpdate(index, { codec: event.target.value as Layer["codec"] })}><option value="json">json</option><option value="kv">kv</option><option value="cef">cef</option><option value="csv">csv</option></select></label>}
        {typeof layer.source === "string" ? <label className="form-field form-field-wide">Источник<input value="$raw" readOnly /></label> : <>
          <label className="form-field">Source Layer<select value={layer.source.layer} onChange={(event) => { if (typeof layer.source === "object") onUpdate(index, { source: { ...layer.source, layer: event.target.value } }); }}>{layers.filter((item) => item.id !== layer.id).map((item) => <option key={item.id} value={item.id}>{item.id}</option>)}</select></label>
          <label className="form-field">JSON Pointer внутри fields<input className="mono" value={layer.source.path} onChange={(event) => { if (typeof layer.source === "object") onUpdate(index, { source: { ...layer.source, path: event.target.value } }); }} placeholder="/$remainder или /field" /></label>
        </>}
      </div>
      {layer.kind === "codec" && <div className="layer-params"><h4>Codec params</h4>{Object.entries(layer.params).map(([key, value], paramIndex) => <div className="applicability-row" key={`${paramIndex}-${key}`}><input value={key} aria-label={`Имя параметра ${key}`} onChange={(event) => { const params = { ...layer.params }; delete params[key]; params[event.target.value] = value; onUpdate(index, { params }); }} placeholder="param" /><CodecParamValue name={key} value={value} onChange={(nextValue) => onUpdate(index, { params: { ...layer.params, [key]: nextValue } })} /><button className="icon-button" onClick={() => { const params = { ...layer.params }; delete params[key]; onUpdate(index, { params }); }} aria-label={`Удалить параметр ${key}`}><Trash2 size={14} /></button></div>)}<button className="button button-secondary" onClick={() => onUpdate(index, { params: { ...layer.params, [`param_${Object.keys(layer.params).length + 1}`]: "" } })}><Plus size={13} /> Параметр</button></div>}
      {index > 0 && <button className="text-button text-danger" onClick={() => onRemove(index)}><Trash2 size={13} /> Удалить слой</button>}
    </details>)}</div>
  </Panel>;
}
