import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import type { ComponentItem } from "../../types";
import { Badge } from "../../ui";
import { kindLabels, referencePattern } from "./helpers";

export function ComponentTree({ root, components, selected, onSelect }: { root: string; components: ComponentItem[]; selected: string | null; onSelect: (name: string) => void }) {
  const byName = new Map(components.map((item) => [item.name, item]));
  function Node({ name, depth }: { name: string; depth: number }) {
    const [open, setOpen] = useState(true);
    const component = byName.get(name);
    if (!component) return <div className="constructor-missing">Неизвестная зависимость: {name}</div>;
    const references = [...(component.pattern ?? "").matchAll(referencePattern)].map((match) => match[1]);
    const uniqueReferences = [...new Set(references)];
    return <div className="constructor-tree-node" style={{ marginLeft: depth ? 16 : 0 }}>
      <div className="constructor-tree-row">
        <button className="tree-toggle" onClick={() => { onSelect(name); if (uniqueReferences.length) setOpen(!open); }}>
          {uniqueReferences.length ? open ? <ChevronDown size={14} /> : <ChevronRight size={14} /> : <span className="tree-leaf-dot" />}
          <Badge tone={component.kind === "literal" ? "success" : component.kind === "atom" ? "info" : "violet"}>{kindLabels[component.kind]}</Badge>
          <strong className="mono">{component.name}</strong>
          {selected === name && <Badge tone="success">выбран</Badge>}
        </button>
      </div>
      {open && uniqueReferences.length > 0 && <div className="constructor-tree-children">{uniqueReferences.map((child) => <Node key={`${name}-${child}`} name={child} depth={depth + 1} />)}</div>}
    </div>;
  }
  return <Node name={root} depth={0} />;
}
