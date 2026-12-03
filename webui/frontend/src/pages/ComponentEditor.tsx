import { useMemo, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { Badge, CodeBlock, Empty } from "../ui";

type ComponentForm = {
  kind: "literal" | "atom" | "composite";
  name: string;
  description: string;
  pattern: string;
  values: string;
  syntax: string;
  positive: string;
  negative: string;
};

const emptyForm: ComponentForm = {
  kind: "atom",
  name: "",
  description: "",
  pattern: "",
  values: "",
  syntax: "grok",
  positive: "",
  negative: "",
};

function lines(value: string) {
  return value.split("\n").map((item) => item.trim()).filter(Boolean);
}

function pretty(value: unknown) {
  return JSON.stringify(value, null, 2);
}

export default function ComponentEditor({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const parsed = useMemo(() => {
    try {
      return JSON.parse(value) as { literals: Record<string, unknown>[]; atoms: Record<string, unknown>[]; composites: Record<string, unknown>[] };
    } catch {
      return { literals: [], atoms: [], composites: [] };
    }
  }, [value]);
  const [form, setForm] = useState<ComponentForm>(emptyForm);
  const [editingName, setEditingName] = useState<string | null>(null);
  const [showEditor, setShowEditor] = useState(false);

  function edit(kind: ComponentForm["kind"], item: Record<string, unknown>) {
    setEditingName(String(item.name));
    setForm({
      kind,
      name: String(item.name),
      description: String(item.description ?? ""),
      pattern: String(item.pattern ?? ""),
      values: Array.isArray(item.values) ? item.values.join("\n") : "",
      syntax: String(item.syntax ?? "grok"),
      positive: Array.isArray(item.positive_examples) ? item.positive_examples.join("\n") : Array.isArray(item.values) ? item.values.join("\n") : "",
      negative: Array.isArray(item.negative_examples) ? item.negative_examples.join("\n") : "",
    });
    setShowEditor(true);
  }

  function saveComponent() {
    const component: Record<string, unknown> = {
      name: form.name.trim(),
      description: form.description.trim(),
      positive_examples: lines(form.positive),
      negative_examples: lines(form.negative),
    };
    if (form.kind === "literal") component.values = lines(form.values);
    else component.pattern = form.pattern;
    if (form.kind === "composite") component.syntax = form.syntax;
    const key = `${form.kind}s` as const;
    const items = parsed[key].filter((item) => item.name !== editingName && item.name !== component.name);
    onChange(pretty({ ...parsed, [key]: [...items, component] }));
    setForm(emptyForm);
    setEditingName(null);
    setShowEditor(false);
  }

  function remove(kind: ComponentForm["kind"], name: string) {
    const key = `${kind}s` as const;
    onChange(pretty({ ...parsed, [key]: parsed[key].filter((item) => item.name !== name) }));
  }

  const all = [
    ...parsed.literals.map((item) => ({ kind: "literal" as const, item })),
    ...parsed.atoms.map((item) => ({ kind: "atom" as const, item })),
    ...parsed.composites.map((item) => ({ kind: "composite" as const, item })),
  ];

  return (
    <div className="component-editor">
      <div className="section-heading">
        <div><h2>Компоненты</h2><p>Добавление и изменение без обязательного JSON</p></div>
        <button className="button button-secondary" onClick={() => { setForm(emptyForm); setEditingName(null); setShowEditor((current) => !current); }}><Plus size={16} /> Добавить</button>
      </div>
      {showEditor && (
        <div className="inline-editor">
          <div className="form-grid">
            <label className="form-field" htmlFor="component-kind">Тип<select id="component-kind" value={form.kind} onChange={(event) => setForm({ ...form, kind: event.target.value as ComponentForm["kind"] })}><option value="literal">Literal</option><option value="atom">Atom</option><option value="composite">Composite</option></select></label>
            <label className="form-field" htmlFor="component-name">Имя<input id="component-name" value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value.toUpperCase().replaceAll(" ", "_") })} placeholder="IPV4" /></label>
            <label className="form-field form-field-wide" htmlFor="component-description">Описание<input id="component-description" value={form.description} onChange={(event) => setForm({ ...form, description: event.target.value })} placeholder="Что означает компонент" /></label>
            {form.kind === "literal" ? (
              <label className="form-field form-field-wide" htmlFor="component-values">Значения, по одному на строку<textarea id="component-values" rows={4} value={form.values} onChange={(event) => setForm({ ...form, values: event.target.value })} placeholder={"Jan\nFeb\nMar"} /></label>
            ) : (
              <label className="form-field form-field-wide" htmlFor="component-pattern">Regex pattern<input id="component-pattern" value={form.pattern} onChange={(event) => setForm({ ...form, pattern: event.target.value })} placeholder="[0-9]{1,2}" /></label>
            )}
            {form.kind === "composite" && <label className="form-field" htmlFor="component-syntax">Syntax<select id="component-syntax" value={form.syntax} onChange={(event) => setForm({ ...form, syntax: event.target.value })}><option value="grok">grok</option><option value="tree">tree</option></select></label>}
            <label className="form-field" htmlFor="component-positive">Положительные примеры<textarea id="component-positive" rows={3} value={form.positive} onChange={(event) => setForm({ ...form, positive: event.target.value })} /></label>
            <label className="form-field" htmlFor="component-negative">Отрицательные примеры<textarea id="component-negative" rows={3} value={form.negative} onChange={(event) => setForm({ ...form, negative: event.target.value })} /></label>
          </div>
          <div className="editor-actions">
            <button className="button button-primary" disabled={!form.name.trim() || (form.kind === "literal" ? !form.values.trim() : !form.pattern.trim())} onClick={saveComponent}>{editingName ? "Сохранить компонент" : "Добавить компонент"}</button>
            <button className="button button-secondary" onClick={() => setShowEditor(false)}>Отмена</button>
          </div>
        </div>
      )}
      {!all.length && <Empty>Пока нет компонентов. Добавьте первый Literal, Atom или Composite.</Empty>}
      <div className="editor-components-list">
        {all.map(({ kind, item }) => (
          <div className="editor-component" key={`${kind}-${String(item.name)}`}>
            <div className="section-heading">
              <div><div className="eyebrow">{kind}</div><h3>{String(item.name)}</h3></div>
              <div className="editor-actions">
                <button className="text-button" onClick={() => edit(kind, item)}>Изменить</button>
                <button className="text-button text-danger" onClick={() => remove(kind, String(item.name))} aria-label={`Удалить ${String(item.name)}`}><Trash2 size={15} /></button>
              </div>
            </div>
            <p className="description">{String(item.description ?? "")}</p>
            {Boolean(item.syntax) && <Badge tone="info">{String(item.syntax)}</Badge>}
            {Boolean(item.pattern) && <CodeBlock>{String(item.pattern)}</CodeBlock>}
            {Array.isArray(item.values) && <CodeBlock>{item.values.join(" | ")}</CodeBlock>}
          </div>
        ))}
      </div>
    </div>
  );
}
