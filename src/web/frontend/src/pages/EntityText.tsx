import { Plus } from "lucide-react";
import { useApi } from "../api";
import type { ComponentItem } from "../types";

export default function EntityText({ text, onInsert }: { text: string; onInsert: (name: string) => void }) {
  const catalog = useApi<{ items: ComponentItem[] }>("/api/components");
  const known = new Map((catalog.data?.items ?? []).map((item) => [item.name, item]));
  const mentioned = new Set<string>();
  const parts = text.split(/(`[^`\n]+`)/).map((part, index) => {
    if (!part.startsWith("`") || !part.endsWith("`")) return part;
    const name = part.slice(1, -1);
    const component = known.get(name);
    if (!component) return <code key={index}>{name}</code>;
    mentioned.add(name);
    return <button key={index} className={`entity-inline entity-${component.kind}`} onClick={() => onInsert(name)} title={`Вставить ${component.kind} в текущую работу`} aria-label={`Вставить ${name}`}><Plus size={12} />{name}</button>;
  });
  return <div className="entity-text"><div className="entity-text-content">{parts}</div>{mentioned.size > 0 && <small className="entity-text-hint">Нажмите на имя компонента, чтобы вставить его в текущую работу.</small>}</div>;
}
