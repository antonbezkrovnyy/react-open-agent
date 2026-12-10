import type { ComponentItem, DiffResult, FieldSpec, ParserItem, PreviewResult } from "../../types";
import type { DraftDetail, WorkRecovery } from "./types";

export const newWorkRecoveryKey = "parser-constructor:new:v1";

export const kindLabels = { literal: "Литерал", atom: "Атом", composite: "Композит" };
export const statusLabels = { added: "Добавлено", removed: "Удалено", changed: "Изменено" };
export const referencePattern = /%\{([A-Z][A-Z0-9_]*)(?::([a-z][a-z0-9_]*))?\}/g;

export function readWorkRecovery(key: string): WorkRecovery | null {
  try {
    const value: unknown = JSON.parse(window.sessionStorage.getItem(key) ?? "null");
    if (!value || typeof value !== "object" || !("version" in value) || value.version !== 1) return null;
    const recovery = value as WorkRecovery;
    if (!Array.isArray(recovery.components) || !Array.isArray(recovery.layers) || !Array.isArray(recovery.fields) || !Array.isArray(recovery.evidence)) return null;
    return recovery;
  } catch {
    return null;
  }
}

export function splitLines(value: string) {
  return value.replaceAll("\r", "").split("\n").filter((item) => item.length > 0);
}

export function newComponentName(value: string) {
  let name = value.trim().toUpperCase().replace(/[^A-Z0-9_]/g, "_").replace(/^_+/, "");
  if (!name) name = "CUSTOM_COMPONENT";
  if (!/^[A-Z]/.test(name)) name = `CUSTOM_${name}`;
  return name;
}

export function emptyComponent(kind: ComponentItem["kind"]): ComponentItem {
  return {
    kind,
    name: "",
    description: "",
    syntax: kind === "composite" ? "tree" : null,
    pattern: kind === "literal" ? null : "",
    values: kind === "literal" ? [] : null,
    dependencies: {},
    positive_examples: [],
    negative_examples: [],
  };
}

export function newField(name: string): FieldSpec {
  return {
    name,
    source: `$.${name}`,
    required: true,
    category: "dynamic",
    type: "string",
    role: "terminal",
    description: name.replaceAll("_", " "),
    value: null,
  };
}

export function capturedField(name: string, value: unknown): FieldSpec {
  const field = newField(name);
  if (typeof value === "number" && Number.isInteger(value)) field.type = "integer";
  else if (typeof value === "boolean") field.type = "boolean";
  else if (value !== null && typeof value === "object") field.type = "json";
  return field;
}

export function componentPayload(component: ComponentItem) {
  const base = {
    name: component.name,
    description: component.description,
    positive_examples: component.positive_examples,
    negative_examples: component.negative_examples,
  };
  if (component.kind === "literal") return { ...base, values: component.values ?? [] };
  if (component.kind === "atom") return { ...base, pattern: component.pattern ?? "" };
  return { ...base, pattern: component.pattern ?? "", syntax: component.syntax ?? "tree" };
}

export function snapshotComponents(snapshot: DraftDetail["snapshot"]): ComponentItem[] {
  const convert = (item: StoredComponentLike, kind: ComponentItem["kind"]): ComponentItem => ({
    kind,
    name: item.name,
    description: item.description,
    syntax: kind === "composite" ? item.syntax ?? "tree" : null,
    pattern: kind === "literal" ? null : item.pattern ?? "",
    values: kind === "literal" ? item.values ?? [] : null,
    dependencies: item.dependencies ?? {},
    positive_examples: item.positive_examples ?? item.values ?? [],
    negative_examples: item.negative_examples,
  });
  return [
    ...snapshot.literals.map((item) => convert(item, "literal")),
    ...snapshot.atoms.map((item) => convert(item, "atom")),
    ...snapshot.composites.map((item) => convert(item, "composite")),
  ];
}

type StoredComponentLike = DraftDetail["snapshot"]["literals"][number];

export function componentsForParser(parser: ParserItem, components: ComponentItem[]) {
  const byName = new Map(components.map((item) => [item.name, item]));
  const required = new Set<string>();
  const pending = parser.layers.map((layer) => layer.composite).filter((name): name is string => Boolean(name));
  while (pending.length) {
    const name = pending.pop()!;
    if (required.has(name)) continue;
    required.add(name);
    const component = byName.get(name);
    if (!component) continue;
    pending.push(...Object.keys(component.dependencies));
    for (const match of (component.pattern ?? "").matchAll(referencePattern)) pending.push(match[1]);
  }
  return components.filter((item) => required.has(item.name));
}

export function capturesFor(root: string, components: ComponentItem[]) {
  const byName = new Map(components.map((item) => [item.name, item]));
  const names: string[] = [];
  const visited = new Set<string>();
  function visit(name: string) {
    if (visited.has(name)) return;
    visited.add(name);
    const component = byName.get(name);
    if (!component) return;
    for (const match of (component.pattern ?? "").matchAll(referencePattern)) {
      if (match[2] && !names.includes(match[2])) names.push(match[2]);
      visit(match[1]);
    }
  }
  visit(root);
  return names;
}

export function componentReference(component: ComponentItem) {
  return component.kind === "atom" ? `%{${component.name}:${component.name.toLowerCase()}}` : `%{${component.name}}`;
}

export function isJsonObject(value: string) {
  try {
    const parsed = JSON.parse(value);
    return parsed !== null && typeof parsed === "object" && !Array.isArray(parsed);
  } catch {
    return false;
  }
}

export function grammarReferences(pattern: string) {
  const references = [...pattern.matchAll(referencePattern)];
  let offset = 0;
  for (const match of references) {
    if (match.index !== offset) return [];
    offset += match[0].length;
  }
  if (offset !== pattern.length) return [];
  return references.map((match) => ({ name: match[1], alias: match[2], raw: match[0] }));
}

export function valueStringPaths(value: unknown) {
  const paths: string[] = [];
  function visit(node: unknown, path: string) {
    if (typeof node === "string") {
      paths.push(path);
      return;
    }
    if (Array.isArray(node)) {
      node.forEach((item, index) => visit(item, `${path}/${index}`));
      return;
    }
    if (node !== null && typeof node === "object") {
      for (const [key, item] of Object.entries(node)) visit(item, `${path}/${key.replaceAll("~", "~0").replaceAll("/", "~1")}`);
    }
  }
  visit(value, "");
  return paths;
}

export function jsonStringPaths(value: string) {
  return isJsonObject(value) ? valueStringPaths(JSON.parse(value)) : [];
}

export function codecTracePaths(preview: PreviewResult | null) {
  const trace = (preview?.result.trace ?? []) as { kind?: string; captures?: unknown }[];
  const codecTrace = [...trace].reverse().find((item) => item.kind === "codec" && item.captures && typeof item.captures === "object");
  return codecTrace ? valueStringPaths(codecTrace.captures) : [];
}

export function definitionDescription(entry: DiffResult["entries"][number]) {
  const value = entry.after ?? entry.before;
  if (value && typeof value === "object" && "description" in value) return String((value as { description: unknown }).description ?? "");
  return "";
}
