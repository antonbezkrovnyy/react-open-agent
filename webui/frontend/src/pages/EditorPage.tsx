import { useEffect, useMemo, useState } from "react";
import { ArrowLeft, ArrowRight, ChevronDown, ChevronRight, Play, Plus, RotateCcw, Save, Send, ShieldCheck, Trash2, WandSparkles, X } from "lucide-react";
import { get } from "../api";
import ComponentLibrary from "./ComponentLibrary";
import AdvisorChat from "./AdvisorChat";
import type { Applicability, ComponentItem, ComponentWork, DiffResult, FieldSpec, Layer, NextComponentsResult, ParserItem, PreviewResult, PublishResult, ValidationResult } from "../types";
import { Badge, CodeBlock, Empty, Loading, PageHeader, Panel } from "../ui";

type EvidenceEditor = { raw: string; expected: Record<string, unknown> };
type ParserDetail = ParserItem & { components: ComponentItem[] };
type StoredComponent = {
  name: string;
  description: string;
  negative_examples: string[];
  values?: string[] | null;
  pattern?: string | null;
  syntax?: string | null;
  dependencies?: Record<string, string>;
  positive_examples?: string[];
};
type DraftDetail = {
  draft_id: string;
  snapshot: {
    parsers: ParserItem[];
    family_descriptions: Record<string, string>;
    literals: StoredComponent[];
    atoms: StoredComponent[];
    composites: StoredComponent[];
  };
};
type WorkRecovery = {
  version: 1;
  id: string;
  family: string;
  description: string;
  familyDescription: string;
  components: ComponentItem[];
  existingNames: string[];
  layers: Layer[];
  applicability: Applicability[];
  fields: FieldSpec[];
  evidence: EvidenceEditor[];
  negative: string[];
  rootComposite: string;
  rootDraftPattern: string;
  detailsUnlocked: boolean;
  selectedName: string | null;
  testRaw: string;
  inputCodec: string;
  inputPath: string;
  formatTouched: boolean;
  pathTouched: boolean;
  draftId: string | null;
  savedWorkKey: string;
};

const newWorkRecoveryKey = "parser-constructor:new:v1";

function readWorkRecovery(key: string): WorkRecovery | null {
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

const kindLabels = { literal: "Литерал", atom: "Атом", composite: "Композит" };
const statusLabels = { added: "Добавлено", removed: "Удалено", changed: "Изменено" };
const referencePattern = /%\{([A-Z][A-Z0-9_]*)(?::([a-z][a-z0-9_]*))?\}/g;

function splitLines(value: string) {
  return value.replaceAll("\r", "").split("\n").filter((item) => item.length > 0);
}

function newComponentName(value: string) {
  let name = value.trim().toUpperCase().replace(/[^A-Z0-9_]/g, "_").replace(/^_+/, "");
  if (!name) name = "CUSTOM_COMPONENT";
  if (!/^[A-Z]/.test(name)) name = `CUSTOM_${name}`;
  return name;
}

function emptyComponent(kind: ComponentItem["kind"]): ComponentItem {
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

function newField(name: string): FieldSpec {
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

function capturedField(name: string, value: unknown): FieldSpec {
  const field = newField(name);
  if (typeof value === "number" && Number.isInteger(value)) field.type = "integer";
  else if (typeof value === "boolean") field.type = "boolean";
  else if (value !== null && typeof value === "object") field.type = "json";
  return field;
}

function componentPayload(component: ComponentItem) {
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

function snapshotComponents(snapshot: DraftDetail["snapshot"]): ComponentItem[] {
  const convert = (item: StoredComponent, kind: ComponentItem["kind"]): ComponentItem => ({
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

function componentsForParser(parser: ParserItem, components: ComponentItem[]) {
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

function capturesFor(root: string, components: ComponentItem[]) {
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

function componentReference(component: ComponentItem) {
  return component.kind === "atom" ? `%{${component.name}:${component.name.toLowerCase()}}` : `%{${component.name}}`;
}

function isJsonObject(value: string) {
  try {
    const parsed = JSON.parse(value);
    return parsed !== null && typeof parsed === "object" && !Array.isArray(parsed);
  } catch {
    return false;
  }
}

function grammarReferences(pattern: string) {
  const references = [...pattern.matchAll(referencePattern)];
  let offset = 0;
  for (const match of references) {
    if (match.index !== offset) return [];
    offset += match[0].length;
  }
  if (offset !== pattern.length) return [];
  return references.map((match) => ({ name: match[1], alias: match[2], raw: match[0] }));
}

function valueStringPaths(value: unknown) {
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

function jsonStringPaths(value: string) {
  return isJsonObject(value) ? valueStringPaths(JSON.parse(value)) : [];
}

function codecTracePaths(preview: PreviewResult | null) {
  const trace = (preview?.result.trace ?? []) as { kind?: string; captures?: unknown }[];
  const codecTrace = [...trace].reverse().find((item) => item.kind === "codec" && item.captures && typeof item.captures === "object");
  return codecTrace ? valueStringPaths(codecTrace.captures) : [];
}

function definitionDescription(entry: DiffResult["entries"][number]) {
  const value = entry.after ?? entry.before;
  if (value && typeof value === "object" && "description" in value) return String((value as { description: unknown }).description ?? "");
  return "";
}

function ComponentTree({ root, components, selected, onSelect }: { root: string; components: ComponentItem[]; selected: string | null; onSelect: (name: string) => void }) {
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

function ValidationView({ title, result }: { title: string; result: ValidationResult | null }) {
  if (!result) return null;
  return <div className="validation-result"><h3>{title} <Badge tone={result.ok ? "success" : "danger"}>{result.ok ? "ОК" : `${result.issues.length} проблем`}</Badge></h3>{!!result.issues.length && <ul>{result.issues.map((issue, index) => <li key={index}><strong>{issue.kind}</strong> · {issue.error}{(issue.name || issue.parser_id || issue.field) && <div className="mono">{issue.name || issue.parser_id || issue.field}</div>}{issue.failing_path && <div>Путь: {issue.failing_path.join(" → ")}</div>}{issue.remaining_input && <div>Остаток: {issue.remaining_input}</div>}</li>)}</ul>}</div>;
}

const booleanCodecParams = new Set(["doublequote", "skipinitialspace", "strict", "strip_keys", "strip_values", "allow_positionals", "allow_empty_keys", "allow_empty_fields", "allow_empty_values"]);
const integerCodecParams = new Set(["expected_columns", "expected_pairs", "max_depth", "max_fields"]);

function CodecParamValue({ name, value, onChange }: { name: string; value: unknown; onChange: (value: unknown) => void }) {
  if (booleanCodecParams.has(name)) return <input type="checkbox" checked={value === true || value === "true"} onChange={(event) => onChange(event.target.checked)} aria-label={`Значение параметра ${name}`} />;
  if (integerCodecParams.has(name)) return <input type="number" min={1} step={1} value={typeof value === "number" ? value : String(value)} onChange={(event) => onChange(event.target.value === "" ? "" : Number(event.target.value))} aria-label={`Значение параметра ${name}`} />;
  if (name === "duplicate_policy") return <select value={String(value)} onChange={(event) => onChange(event.target.value)} aria-label={`Значение параметра ${name}`}><option value="error">error</option><option value="first">first</option><option value="last">last</option></select>;
  if (name === "field_names" || name === "positional_names") return <input value={typeof value === "string" ? value : JSON.stringify(value)} onChange={(event) => { try { onChange(JSON.parse(event.target.value)); } catch { onChange(event.target.value); } }} placeholder={name === "field_names" ? '["field_1","field_2"]' : '{"1":"field_1"}'} aria-label={`Значение параметра ${name}`} />;
  return <input value={typeof value === "string" ? value : JSON.stringify(value)} onChange={(event) => onChange(event.target.value)} placeholder="value" aria-label={`Значение параметра ${name}`} />;
}

export default function EditorPage({ parserId, draftIdentifier, draftParserId, initialRaw, onPublished }: { parserId?: string; draftIdentifier?: string; draftParserId?: string; initialRaw?: string; onPublished?: () => void }) {
  const recoveryKey = parserId
    ? `parser-constructor:parser:${encodeURIComponent(parserId)}:v1`
    : draftIdentifier
      ? `parser-constructor:draft:${encodeURIComponent(draftIdentifier)}:${encodeURIComponent(draftParserId ?? "")}:v1`
      : newWorkRecoveryKey;
  const [initialRecovery] = useState<WorkRecovery | null>(() => readWorkRecovery(recoveryKey));
  const [id, setId] = useState(initialRecovery?.id ?? "");
  const [family, setFamily] = useState(initialRecovery?.family ?? "");
  const [description, setDescription] = useState(initialRecovery?.description ?? "");
  const [familyDescription, setFamilyDescription] = useState(initialRecovery?.familyDescription ?? "");
  const [components, setComponents] = useState<ComponentItem[]>(initialRecovery?.components ?? []);
  const [existingNames, setExistingNames] = useState<Set<string>>(new Set(initialRecovery?.existingNames ?? []));
  const [layers, setLayers] = useState<Layer[]>(initialRecovery?.layers ?? []);
  const [applicability, setApplicability] = useState<Applicability[]>(initialRecovery?.applicability ?? []);
  const [fields, setFields] = useState<FieldSpec[]>(initialRecovery?.fields ?? []);
  const [evidence, setEvidence] = useState<EvidenceEditor[]>(initialRecovery?.evidence ?? []);
  const [negative, setNegative] = useState<string[]>(initialRecovery?.negative ?? []);
  const [rootComposite, setRootComposite] = useState(initialRecovery?.rootComposite ?? "");
  const [rootDraftPattern, setRootDraftPattern] = useState(initialRecovery?.rootDraftPattern ?? "");
  const [detailsUnlocked, setDetailsUnlocked] = useState(initialRecovery?.detailsUnlocked ?? false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [selectedName, setSelectedName] = useState<string | null>(initialRecovery?.selectedName ?? null);
  const [testRaw, setTestRaw] = useState(initialRaw ?? initialRecovery?.testRaw ?? "");
  const [inputCodec, setInputCodec] = useState(initialRecovery?.inputCodec ?? "text");
  const [inputPath, setInputPath] = useState(initialRecovery?.inputPath ?? "/message");
  const [formatTouched, setFormatTouched] = useState(initialRecovery?.formatTouched ?? false);
  const [pathTouched, setPathTouched] = useState(initialRecovery?.pathTouched ?? false);
  const [preview, setPreview] = useState<PreviewResult | null>(null);
  const [previewRaw, setPreviewRaw] = useState("");
  const [previewCodec, setPreviewCodec] = useState("text");
  const [previewWorkKey, setPreviewWorkKey] = useState("");
  const [draftId, setDraftId] = useState<string | null>(initialRecovery?.draftId ?? null);
  const [diff, setDiff] = useState<DiffResult | null>(null);
  const [componentValidation, setComponentValidation] = useState<ValidationResult | null>(null);
  const [releaseValidation, setReleaseValidation] = useState<ValidationResult | null>(null);
  const [published, setPublished] = useState<PublishResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState(initialRecovery ? "Восстановлена работа этой вкладки после перезагрузки." : "");
  const [busy, setBusy] = useState(false);
  const [savedWorkKey, setSavedWorkKey] = useState(initialRecovery?.savedWorkKey ?? "");
  const [restorePending, setRestorePending] = useState(Boolean(parserId || draftIdentifier));
  const [validatedWorkKey, setValidatedWorkKey] = useState("");
  const [executedWorkKey, setExecutedWorkKey] = useState("");
  const [nextResult, setNextResult] = useState<NextComponentsResult | null>(null);
  const [nextBusy, setNextBusy] = useState(false);

  const selected = components.find((item) => item.name === selectedName) ?? null;
  const previewMatched = preview?.result.matched ?? preview?.result.matched_prefix ?? "";
  const rootComponent = components.find((item) => item.name === rootComposite && item.kind === "composite") ?? null;
  const rootPattern = rootComponent?.pattern ?? rootDraftPattern;
  const currentReferences = useMemo(() => grammarReferences(rootPattern), [rootPattern]);

  function captureValue(alias: string | undefined) {
    if (!alias || previewWorkKey !== previewKey) return null;
    const value = preview?.result.captures?.[alias];
    if (value === undefined || value === null) return null;
    return typeof value === "string" ? value : JSON.stringify(value);
  }

  const jsonPaths = useMemo(() => inputCodec === "json" ? jsonStringPaths(testRaw) : [], [inputCodec, testRaw]);
  const composites = components.filter((item) => item.kind === "composite" && item.name);
  const currentLayers = useMemo(() => rootComposite ? (layers.length ? layers.map((layer) => layer.source === "$raw" && layer.kind === "pattern" ? { ...layer, composite: rootComposite } : layer) : inputLayers(rootComposite)) : layers.length ? layers : inputLayers(null), [layers, rootComposite, inputCodec, inputPath]);

  function inputLayers(root: string | null, codec = inputCodec, path = inputPath): Layer[] {
    if (codec === "text") return root ? [{ id: "root", source: "$raw", kind: "pattern", mode: "fullmatch", composite: root, codec: null, params: {} }] : [];
    const decode: Layer = { id: "decode", source: "$raw", kind: "codec", mode: "fullmatch", composite: null, codec, params: {} };
    if (!root) return [decode];
    return [decode, { id: "root", source: { layer: "decode", path }, kind: "pattern", mode: "fullmatch", composite: root, codec: null, params: {} }];
  }

  function withRootLayers(current: Layer[], root: string) {
    if (current.some((layer) => layer.composite === root)) return current;
    if (!current.length) return inputLayers(root);
    if (inputCodec !== "text" && current.some((layer) => layer.id === "decode" && layer.kind === "codec")) return [...current, inputLayers(root)[1]];
    return current;
  }

  function updateRaw(value: string) {
    setTestRaw(value);
    setNextResult(null);
    const isObject = isJsonObject(value);
    const paths = isObject ? jsonStringPaths(value) : [];
    if (inputCodec === "json") {
      if (!pathTouched && paths.length && !paths.includes(inputPath)) {
        const nextPath = paths[0];
        setInputPath(nextPath);
        setLayers((current) => current.map((layer) => layer.composite === rootComposite ? { ...layer, source: { layer: "decode", path: nextPath } } : layer));
      }
      return;
    }
    if (formatTouched || inputCodec !== "text" || !isObject) return;
    const nextPath = !pathTouched && paths.length && !paths.includes(inputPath) ? paths[0] : inputPath;
    setInputPath(nextPath);
    setInputCodec("json");
    setLayers(inputLayers(rootComposite || null, "json", nextPath));
  }

  function parserDefinition(preview = false, schema = fields, layerList = currentLayers): ParserItem {
    return {
      parser_id: preview ? id || "preview.event" : id,
      title: id,
      family: preview ? family || "preview" : family,
      description,
      count: 0,
      required_fields: schema.filter((field) => field.required).map((field) => field.name),
      record_schema: schema,
      layers: layerList,
      applicability,
      example: evidence[0]?.raw ?? null,
      evidence: preview && !evidence.length ? [{ raw: testRaw, expected: {} }] : evidence,
      negative_evidence: preview && !negative.length ? ["preview-negative"] : negative,
    };
  }

  function payload(componentOnly = false, preview = false, schema = fields, layerList = currentLayers) {
    return {
      literals: components.filter((item) => item.kind === "literal").map(componentPayload),
      atoms: components.filter((item) => item.kind === "atom").map(componentPayload),
      composites: components.filter((item) => item.kind === "composite").map(componentPayload),
      parsers: componentOnly && inputCodec === "text" ? [] : [parserDefinition(preview, schema, layerList)],
      family_descriptions: family ? { [family]: familyDescription || description } : {},
    };
  }
  const workKey = JSON.stringify(payload());
  const previewKey = JSON.stringify({ workKey, raw: testRaw });
  const previewPaths = useMemo(() => previewWorkKey === previewKey ? codecTracePaths(preview) : [], [preview, previewWorkKey, previewKey]);
  const codecPaths = inputCodec === "json" ? jsonPaths : previewPaths;

  useEffect(() => {
    if (restorePending) return;
    const recovery: WorkRecovery = {
      version: 1,
      id,
      family,
      description,
      familyDescription,
      components,
      existingNames: [...existingNames],
      layers,
      applicability,
      fields,
      evidence,
      negative,
      rootComposite,
      rootDraftPattern,
      detailsUnlocked,
      selectedName,
      testRaw,
      inputCodec,
      inputPath,
      formatTouched,
      pathTouched,
      draftId,
      savedWorkKey,
    };
    try {
      window.sessionStorage.setItem(recoveryKey, JSON.stringify(recovery));
    } catch {
      return;
    }
  }, [recoveryKey, restorePending, id, family, description, familyDescription, components, existingNames, layers, applicability, fields, evidence, negative, rootComposite, rootDraftPattern, detailsUnlocked, selectedName, testRaw, inputCodec, inputPath, formatTouched, pathTouched, draftId, savedWorkKey]);

  function applyParser(parser: ParserItem, parserComponents: ComponentItem[], familyDescription: string, activeNames?: Set<string>) {
    setPathTouched(true);
    setId(parser.parser_id);
    setFamily(parser.family);
    setDescription(parser.description);
    setFamilyDescription(familyDescription);
    setComponents(parserComponents);
    setExistingNames(activeNames ?? new Set(parserComponents.map((item) => item.name)));
    setLayers(parser.layers);
    setApplicability(parser.applicability);
    setFields(parser.record_schema);
    setEvidence(parser.evidence);
    setNegative(parser.negative_evidence);
    setTestRaw(parser.example ?? parser.evidence[0]?.raw ?? "");
    const patternLayer = parser.layers.find((layer) => layer.composite);
    const codecLayer = parser.layers.find((layer) => layer.source === "$raw" && layer.kind === "codec");
    setRootComposite(patternLayer?.composite ?? "");
    setSelectedName(patternLayer?.composite ?? null);
    setInputCodec(codecLayer?.codec ?? "text");
    setInputPath(typeof patternLayer?.source === "object" ? patternLayer.source.path : "/message");
  }

  function applyRecovery(recovery: WorkRecovery | null) {
    if (!recovery) return;
    setId(recovery.id);
    setFamily(recovery.family);
    setDescription(recovery.description);
    setFamilyDescription(recovery.familyDescription);
    setComponents(recovery.components);
    setExistingNames(new Set(recovery.existingNames));
    setLayers(recovery.layers);
    setApplicability(recovery.applicability);
    setFields(recovery.fields);
    setEvidence(recovery.evidence);
    setNegative(recovery.negative);
    setRootComposite(recovery.rootComposite);
    setRootDraftPattern(recovery.rootDraftPattern);
    setDetailsUnlocked(recovery.detailsUnlocked);
    setSelectedName(recovery.selectedName);
    setTestRaw(initialRaw ?? recovery.testRaw);
    setInputCodec(recovery.inputCodec);
    setInputPath(recovery.inputPath);
    setFormatTouched(recovery.formatTouched);
    setPathTouched(recovery.pathTouched);
    setDraftId(draftIdentifier ?? recovery.draftId);
    setSavedWorkKey(recovery.savedWorkKey);
  }

  useEffect(() => {
    if (!parserId && !draftIdentifier) return;
    setFormatTouched(true);
    setBusy(true);
    setRestorePending(true);
    if (parserId) {
      get<ParserDetail>(`/api/parsers/${parserId}`)
        .then((parser) => {
          applyParser(parser, parser.components, parser.family_description ?? "");
          applyRecovery(initialRecovery);
        })
        .catch((reason) => setError(reason instanceof Error ? reason.message : String(reason)))
        .finally(() => setBusy(false));
      return;
    }
    Promise.all([
      get<DraftDetail>(`/api/drafts/${draftIdentifier}`),
      get<{ items: ComponentItem[] }>("/api/components"),
    ])
      .then(([draft, active]) => {
        const parser = draft.snapshot.parsers.find((item) => item.parser_id === draftParserId) ?? draft.snapshot.parsers[0];
        if (!parser) throw new Error("В draft нет ParserDefinition");
        const draftComponents = componentsForParser(parser, snapshotComponents(draft.snapshot));
        applyParser(parser, draftComponents, draft.snapshot.family_descriptions[parser.family] ?? "", new Set(active.items.map((item) => item.name)));
        setDraftId(draft.draft_id);
        setDetailsUnlocked(true);
        applyRecovery(initialRecovery);
      })
      .catch((reason) => setError(reason instanceof Error ? reason.message : String(reason)))
      .finally(() => setBusy(false));
  }, [parserId, draftIdentifier, draftParserId]);

  useEffect(() => {
    const identityReady = draftIdentifier ? draftId === draftIdentifier : Boolean(parserId && id === parserId);
    if (!restorePending || busy || !identityReady) return;
    setSavedWorkKey(initialRecovery?.savedWorkKey ?? workKey);
    setValidatedWorkKey("");
    setExecutedWorkKey("");
    setRestorePending(false);
  }, [restorePending, busy, draftIdentifier, draftId, parserId, id, workKey, initialRecovery]);

  useEffect(() => {
    if (initialRaw !== undefined) updateRaw(initialRaw);
  }, [initialRaw]);

  useEffect(() => {
    const roots = [...new Set(currentLayers.map((layer) => layer.composite).filter((name): name is string => Boolean(name)))];
    const names = [...new Set(roots.flatMap((root) => capturesFor(root, components)))];
    if (!names.length) return;
    setFields((current) => {
      const existing = new Map(current.map((field) => [field.name, field]));
      const retained = current.filter((field) => !names.includes(field.name));
      return [...names.map((name) => existing.get(name) ?? newField(name)), ...retained];
    });
  }, [currentLayers, components]);

  function rootName() {
    return `${(id || family || "custom.event").toUpperCase().replace(/[^A-Z0-9_]/g, "_")}_ROOT`;
  }

  function createRoot(pattern = "") {
    const component = emptyComponent("composite");
    component.name = rootName();
    component.pattern = pattern;
    component.description = `Root grammar для ${id || "нового парсера"}`;
    setComponents((current) => [...current, component]);
    setRootComposite(component.name);
    setLayers((current) => withRootLayers(current, component.name));
    setSelectedName(component.name);
  }

  function updateRootPattern(value: string) {
    setRootDraftPattern(value);
    setNextResult(null);
    if (rootComponent) updateComponent(rootComponent.name, { pattern: value });
    else createRoot(value);
  }

  function moveReference(index: number, direction: -1 | 1) {
    const target = index + direction;
    if (target < 0 || target >= currentReferences.length) return;
    const next = [...currentReferences];
    [next[index], next[target]] = [next[target], next[index]];
    updateRootPattern(next.map((item) => item.raw).join(""));
  }

  function removeReference(index: number) {
    updateRootPattern(currentReferences.filter((_, itemIndex) => itemIndex !== index).map((item) => item.raw).join(""));
  }

  function selectFamily(name: string, description: string) {
    setFamily(name);
    setFamilyDescription((current) => current || description);
    setDetailsUnlocked(true);
    setLibraryOpen(false);
    setNotice(`Family ${name} выбрано. Можно продолжить сборку parser.`);
  }

  function changeInputCodec(codec: string) {
    setFormatTouched(true);
    const paths = codec === "json" ? jsonStringPaths(testRaw) : [];
    const nextPath = !pathTouched && paths.length && !paths.includes(inputPath) ? paths[0] : inputPath;
    setInputPath(nextPath);
    setInputCodec(codec);
    setLayers(inputLayers(rootComposite || null, codec, nextPath));
  }

  function changeInputPath(path: string) {
    setPathTouched(true);
    setInputPath(path);
    if (inputCodec === "text") return;
    setLayers((current) => current.map((layer) => layer.composite === rootComposite ? { ...layer, source: { layer: "decode", path } } : layer));
  }

  function changeRootComposite(name: string) {
    setRootComposite(name);
    setSelectedName(name || null);
    setLayers((current) => current.map((layer) => {
      if (layer.kind !== "pattern") return layer;
      return layer.id === "root" || layer.composite === rootComposite ? { ...layer, composite: name || null } : layer;
    }));
  }

  function addComponent(kind: ComponentItem["kind"]) {
    const component = emptyComponent(kind);
    const suffix = components.length + 1;
    component.name = `${kind === "literal" ? "LITERAL" : kind === "atom" ? "ATOM" : "COMPOSITE"}_${suffix}`;
    setComponents((current) => [...current, component]);
    setSelectedName(component.name);
    if (kind === "composite" && !rootComposite) setRootComposite(component.name);
  }

  function createFromLibrary(kind: ComponentItem["kind"], requestedName: string) {
    const name = newComponentName(requestedName);
    if (components.some((item) => item.name === name)) {
      setError(`${name} уже есть в работе. Сначала переиспользуйте существующий компонент.`);
      return;
    }
    const component = emptyComponent(kind);
    component.name = name;
    setComponents((current) => [...current, component]);
    setSelectedName(name);
    if (kind === "composite" && !rootComposite) setRootComposite(name);
    setDetailsUnlocked(true);
    setLibraryOpen(false);
    setNotice(`${name} создан как новый ${kindLabels[kind]}. Заполните определение и примеры.`);
  }

  function addLayer(kind: Layer["kind"]) {
    if (kind === "pattern" && !currentLayers.length) {
      createRoot();
      return;
    }
    const parent = currentLayers.at(-1);
    const layer: Layer = {
      id: `layer_${currentLayers.length + 1}`,
      source: parent ? { layer: parent.id, path: "/$remainder" } : "$raw",
      kind,
      mode: "fullmatch",
      composite: kind === "pattern" ? rootComposite || null : null,
      codec: kind === "codec" ? "json" : null,
      params: {},
    };
    setLayers([...currentLayers, layer]);
  }

  function updateLayer(index: number, patch: Partial<Layer>) {
    const previousId = currentLayers[index]?.id;
    setLayers(currentLayers.map((layer, layerIndex) => {
      const updated = layerIndex === index ? { ...layer, ...patch } : layer;
      if (previousId && patch.id && typeof layer.source === "object" && layer.source.layer === previousId) {
        return { ...updated, source: { ...layer.source, layer: patch.id } };
      }
      return updated;
    }));
  }

  async function insertByName(name: string) {
    setError(null);
    try {
      const result = await get<{ items: ComponentItem[] }>("/api/components");
      const registryNames = new Set(result.items.map((item) => item.name));
      const byName = new Map([...result.items, ...components].map((item) => [item.name, item]));
      const component = byName.get(name);
      if (!component) throw new Error(`Компонент ${name} не найден`);
      const closure = new Set<string>();
      function visit(componentName: string) {
        if (closure.has(componentName)) return;
        closure.add(componentName);
        for (const dependency of Object.keys(byName.get(componentName)?.dependencies ?? {})) visit(dependency);
      }
      visit(name);

      let next = [...components];
      for (const componentName of closure) {
        const item = byName.get(componentName);
        if (item && !next.some((current) => current.name === componentName)) next.push(item);
      }
      let target = next.find((item) => item.name === selectedName && item.kind === "composite")
        ?? next.find((item) => item.name === rootComposite && item.kind === "composite");
      if (!target || (target.name === name && !rootComposite)) {
        target = emptyComponent("composite");
        target.name = rootName();
        target.description = `Root grammar для ${id || "нового парсера"}`;
        target.pattern = componentReference(component);
        next = [...next, target];
      } else if (target.name !== name) {
        const reference = componentReference(component);
        next = next.map((item) => item.name === target?.name ? { ...item, pattern: `${item.pattern ?? ""}${reference}` } : item);
      }
      const targetName = target.name;
      if (!rootComposite) {
        setRootComposite(targetName);
        setLayers((current) => withRootLayers(current, targetName));
      }
      setComponents(next);
      setExistingNames((current) => new Set([...current, ...[...closure].filter((componentName) => registryNames.has(componentName))]));
      setSelectedName(targetName);
      setNotice(targetName === name
        ? `${name} теперь является root Composite текущего парсера.`
        : `${name} вставлен в ${targetName}. Следующий компонент будет добавлен туда же.`);
      setLibraryOpen(false);
      setNextResult(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  function updateComponent(name: string, patch: Partial<ComponentItem>) {
    const nextName = patch.name;
    if (!nextName || nextName === name) {
      setComponents((current) => current.map((item) => item.name === name ? { ...item, ...patch } : item));
      return;
    }
    if (components.some((item) => item.name === nextName)) {
      setError(`${nextName} уже существует в работе. Выберите другое имя.`);
      return;
    }
    const replaceReference = (value: string) => value.replace(referencePattern, (reference, referencedName) => referencedName === name ? reference.replace(name, nextName) : reference);
    setComponents((current) => current.map((item) => {
      const updated = item.name === name ? { ...item, ...patch } : item;
      return {
        ...updated,
        pattern: updated.pattern === null ? null : replaceReference(updated.pattern),
        dependencies: Object.fromEntries(Object.entries(updated.dependencies).map(([dependency, hash]) => [dependency === name ? nextName : dependency, hash])),
      };
    }));
    setRootDraftPattern((current) => replaceReference(current));
    setRootComposite((current) => current === name ? nextName : current);
    setSelectedName((current) => current === name ? nextName : current);
    setLayers((current) => current.map((layer) => layer.composite === name ? { ...layer, composite: nextName } : layer));
    setExistingNames((current) => new Set([...current].map((item) => item === name ? nextName : item)));
    setError(null);
  }

  function deleteNewComponent(component: ComponentItem) {
    const usedBy = components.filter((item) => item.name !== component.name && (
      Object.keys(item.dependencies).includes(component.name) || [...(item.pattern ?? "").matchAll(referencePattern)].some((match) => match[1] === component.name)
    )).map((item) => item.name);
    const usedByLayer = component.name !== rootComposite && layers.some((layer) => layer.composite === component.name);
    if (usedBy.length || usedByLayer) {
      setError(`${component.name} используется${usedBy.length ? ` в ${usedBy.join(", ")}` : " в Layer DAG"}. Сначала удалите ссылки на него.`);
      return;
    }
    setComponents((current) => current.filter((item) => item.name !== component.name));
    if (component.name === rootComposite) {
      setRootComposite("");
      setRootDraftPattern("");
      setLayers([]);
    }
    setSelectedName(null);
    setError(null);
    setNotice(`${component.name} удалён из работы.`);
  }

  async function findNext() {
    if (!testRaw) {
      setError("Сначала вставьте RAW для подбора следующего компонента.");
      return;
    }
    setNextBusy(true);
    setError(null);
    try {
      setNextResult(await get<NextComponentsResult>("/api/workbench/next", {
        method: "POST",
        body: JSON.stringify({
          ...payload(),
          raw: testRaw,
          parser_id: id || "preview.event",
          component_name: rootComposite || null,
        }),
      }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setNextBusy(false);
    }
  }

  async function execute(target: "component" | "parser") {
    if (target === "parser" && inputCodec === "text" && !fields.length) {
      setError("Добавьте хотя бы один capture в grammar, например %{NAME:field}.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const componentOnly = target === "component";
      const result = await get<PreviewResult>("/api/workbench/preview", {
        method: "POST",
        body: JSON.stringify({
          ...payload(componentOnly, true),
          raw: testRaw,
          component_name: componentOnly ? selectedName : null,
          parser_id: componentOnly ? null : id || "preview.event",
        }),
      });
      let nextFields = fields;
      let nextLayers = currentLayers;
      if (inputCodec !== "text" && !pathTouched) {
        const paths = codecTracePaths(result);
        if (paths.length && !paths.includes(inputPath)) {
          const nextPath = paths[0];
          setInputPath(nextPath);
          nextLayers = currentLayers.map((layer) => layer.composite === rootComposite ? { ...layer, source: { layer: "decode", path: nextPath } } : layer);
          setLayers((current) => current.map((layer) => layer.composite === rootComposite ? { ...layer, source: { layer: "decode", path: nextPath } } : layer));
        }
      }
      if (target === "parser" && result.result.ok) {
        const captures = Object.entries(result.result.captures ?? {});
        const existing = new Set(fields.map((field) => field.name));
        nextFields = [...fields, ...captures.filter(([name]) => !existing.has(name)).map(([name, value]) => capturedField(name, value))];
        setFields(nextFields);
        setDetailsUnlocked(true);
      }
      const resultWorkKey = JSON.stringify(payload(false, false, nextFields, nextLayers));
      setPreview(result);
      setPreviewRaw(result.input ?? testRaw);
      setPreviewCodec(inputCodec);
      setPreviewWorkKey(JSON.stringify({ workKey: resultWorkKey, raw: testRaw }));
      if (target === "parser" && result.result.ok) setExecutedWorkKey(resultWorkKey);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function loadDiff(identifier: string) {
    setDiff(await get<DiffResult>(`/api/drafts/${identifier}/diff`));
  }

  async function save() {
    setError(null);
    if (!id || !family || !currentLayers.length || !evidence.length || !negative.length || !fields.some((field) => field.required)) {
      setError("Для draft нужны parser_id, Family, хотя бы один Layer, обязательное поле, положительный и отрицательный примеры.");
      return;
    }
    setBusy(true);
    const createNewDraft = !draftId || published?.ok;
    setPublished(null);
    try {
      const result = await get<{ ok: boolean; error?: string; draft_id: string }>(!createNewDraft ? `/api/drafts/${draftId}` : "/api/drafts", { method: createNewDraft ? "POST" : "PUT", body: JSON.stringify(payload()) });
      if (!result.ok) throw new Error(result.error || "Не удалось сохранить draft");
      setDraftId(result.draft_id);
      setSavedWorkKey(workKey);
      setValidatedWorkKey("");
      setExecutedWorkKey("");
      await loadDiff(result.draft_id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function validate(scope: "components" | "release") {
    if (!draftId) return;
    setBusy(true);
    setError(null);
    try {
      const result = await get<ValidationResult>(`/api/drafts/${draftId}/validate?scope=${scope}`, { method: "POST" });
      if (scope === "components") setComponentValidation(result);
      else {
        setReleaseValidation(result);
        setValidatedWorkKey(result.ok ? workKey : "");
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function publish() {
    if (!draftId) return;
    setBusy(true);
    setError(null);
    try {
      const result = await get<PublishResult>(`/api/drafts/${draftId}/publish`, { method: "POST" });
      setPublished(result);
      if (result.ok) onPublished?.();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  function applyAgentWork(next: ComponentWork) {
    setComponents(snapshotComponents(next));
    const parser = next.parsers[0];
    if (parser) {
      setLayers(parser.layers);
      setFields(parser.record_schema);
      setEvidence(parser.evidence);
      setNegative(parser.negative_evidence);
      const patternLayer = parser.layers.find((layer) => layer.composite);
      setRootComposite(patternLayer?.composite ?? "");
      setSelectedName(patternLayer?.composite ?? null);
    }
    setNextResult(null);
    setDetailsUnlocked(true);
    setNotice("Консультант обновил текущую рабочую копию. Проверьте preview перед сохранением.");
  }

  function openAgentDraft(identifier: string) {
    window.location.hash = `draft/${encodeURIComponent(identifier)}/${encodeURIComponent(id || "preview.event")}`;
  }

  function resetWork() {
    if (!window.confirm("Удалить локальную копию и несохранённые изменения на этой странице? Сохранённые drafts и releases останутся без изменений.")) return;
    try {
      window.sessionStorage.removeItem(recoveryKey);
    } finally {
      window.location.reload();
    }
  }

  const canPublish = Boolean(draftId && savedWorkKey === workKey && validatedWorkKey === workKey && executedWorkKey === workKey);
  const hasWork = Boolean(id || family || description || testRaw || components.length || layers.length || evidence.length || negative.length);
  const hasSavedWork = Boolean((draftId || parserId) && savedWorkKey === workKey);
  const workStatus = hasSavedWork ? (draftId ? "Сохранённый draft" : "Активный release") : (draftId || parserId ? "Есть несохранённые изменения" : "Несохранённая работа");

  return (
    <>
      <PageHeader
        eyebrow="КОНСТРУКТОР PARSER REGISTRY"
        title={parserId || draftIdentifier ? `Парсер ${id || draftParserId || "draft"}` : "Новый парсер"}
        description="Ищите и переиспользуйте компоненты, собирайте дерево и выполняйте текущее состояние без сохранения. JSON не требуется."
        actions={<div className="editor-actions"><Badge tone={!draftId && !parserId ? "neutral" : hasSavedWork ? "info" : "danger"}>{workStatus}</Badge>{hasWork && <button className="text-button" onClick={resetWork}><RotateCcw size={14} /> Начать заново</button>}</div>}
      />
      {error && <div className="error-summary" role="alert"><strong>Нужно исправить</strong><p>{error}</p></div>}
      {notice && <div className="insert-notice" role="status"><strong>Готово:</strong> {notice}</div>}
      <div className="constructor-layout constructor-layout-focused">
        <div className="constructor-main">
          {detailsUnlocked && <Panel>
            <div className="section-heading"><div><h2>Определение</h2><p>Только данные, которые нельзя вывести автоматически</p></div></div>
            <div className="form-grid">
              <label className="form-field">Идентификатор парсера<input value={id} onChange={(event) => setId(event.target.value)} placeholder="vendor.product.event" /></label>
              <label className="form-field">Семейство<input value={family} onChange={(event) => setFamily(event.target.value)} placeholder="vendor.product" /></label>
              <label className="form-field form-field-wide">Описание<textarea rows={2} value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Что за событие разбирается" /></label>
              <label className="form-field form-field-wide">Описание семейства<textarea rows={2} value={familyDescription} onChange={(event) => setFamilyDescription(event.target.value)} placeholder="Общая область всех веток Family" /></label>
            </div>
          </Panel>}
          <Panel className="parser-pattern-panel parser-pattern-focused">
            <div className="section-heading"><div><h2>Соберите parser</h2><p>Одно поле для grammar. Нажимайте + и добавляйте сущности из существующей библиотеки.</p></div>{rootComponent && <Badge tone="violet">{rootComponent.name}</Badge>}</div>
            <div className="input-format-controls">
              <label className="form-field">Формат входа<select value={inputCodec} onChange={(event) => changeInputCodec(event.target.value)}><option value="text">Обычный текст</option><option value="json">JSON</option><option value="kv">Key=value</option><option value="cef">CEF</option><option value="csv">CSV</option></select></label>
              {inputCodec !== "text" && <><label className="form-field">Путь к строке после codec<input className="mono" list={codecPaths.length ? "codec-string-paths" : undefined} value={inputPath} onChange={(event) => changeInputPath(event.target.value)} placeholder="/message или /event/payload" /></label>{inputCodec !== "text" && !!codecPaths.length && <datalist id="codec-string-paths">{codecPaths.map((path) => <option key={path} value={path} />)}</datalist>}</>}
            </div>
            {inputCodec !== "text" && <p className="description input-format-hint">Сначала {inputCodec.toUpperCase()} извлекает поля. {rootComposite ? <>Компоненты ниже применяются к строке по пути {inputPath || "—"}.</> : "Можно сразу выполнить codec или добавить grammar для строкового поля."}</p>}
            <details className="grammar-source" open={!currentReferences.length}><summary>Текстовая grammar <Badge tone="neutral">advanced</Badge></summary><label className="form-field">Pattern / tree grammar<textarea className="code-input parser-pattern-input" rows={8} value={rootPattern} onChange={(event) => updateRootPattern(event.target.value)} placeholder="%{BSD_DATETIME_NO_YEAR}%{SP}%{HOSTNAME:host}…" /></label></details>
            {!!currentReferences.length && <div className="grammar-references" aria-label="Компоненты grammar">{currentReferences.map((reference, index) => <div className="grammar-reference" key={`${index}-${reference.raw}`}><span className="mono">{reference.name}{reference.alias && <small>:{reference.alias}</small>}{captureValue(reference.alias) !== null && <small className="chip-capture"> → {captureValue(reference.alias)}</small>}</span><button className="icon-button" disabled={index === 0} onClick={() => moveReference(index, -1)} aria-label={`Переместить ${index + 1} ${reference.name} влево`}><ArrowLeft size={13} /></button><button className="icon-button" disabled={index === currentReferences.length - 1} onClick={() => moveReference(index, 1)} aria-label={`Переместить ${index + 1} ${reference.name} вправо`}><ArrowRight size={13} /></button><button className="icon-button text-danger" onClick={() => removeReference(index)} aria-label={`Удалить ${index + 1} ${reference.name} из grammar`}><X size={13} /></button></div>)}</div>}
            <div className="editor-actions"><button className="button button-primary" onClick={() => setLibraryOpen(true)}><Plus size={17} /> Добавить сущность</button><button className="button button-secondary" disabled={nextBusy || !testRaw} onClick={findNext}><WandSparkles size={15} /> {nextBusy ? "Подбираем…" : "Подобрать следующий"}</button><button className="button button-secondary" onClick={() => setLibraryOpen(true)}>Анализировать RAW</button><button className="button button-primary" disabled={busy || !currentLayers.length} onClick={() => execute("parser")}><Play size={15} /> Выполнить parser</button><button className="text-button" onClick={() => setDetailsUnlocked(true)}>Настроить результат</button></div>
            {nextResult && <div className="library-results next-results"><div className="section-heading"><div><h3>Следующий компонент</h3><p>Кандидаты совпали с началом текущего остатка, а не с произвольным местом RAW.</p></div></div><div className="raw-preview"><mark>{nextResult.input.slice(0, nextResult.matched_current.length)}</mark><span>{nextResult.residual}</span></div>{nextResult.done && <Empty>Текущий вход уже покрыт полностью</Empty>}{!nextResult.done && !nextResult.items.length && <Empty>Для начала остатка подходящих компонентов не найдено. Используйте поиск или создайте новый.</Empty>}<div className="next-chip-grid">{nextResult.items.map((item) => <button className="next-chip" key={`${item.kind}-${item.name}`} title={item.description} onClick={() => void insertByName(item.name)}><span className="next-chip-title"><Plus size={14} /><strong className="mono">{item.name}</strong><Badge tone={item.kind === "literal" ? "success" : item.kind === "atom" ? "info" : "violet"}>{kindLabels[item.kind]}</Badge></span><code>Захватит: {item.matched}</code><small>Останется: {nextResult.residual.slice(item.matched.length) || "ничего"}</small><small>{item.parsers_count} parsers · {item.composites_count} composites</small></button>)}</div>{!nextResult.complete && <p className="description">Проверка остановлена по deadline; список может быть неполным.</p>}</div>}
          </Panel>
          {detailsUnlocked && <>
          <Panel>
            <div className="section-heading"><div><h2>Layer DAG</h2><p>Root читает $raw; следующие Layers читают fields предыдущего слоя через layer + path</p></div><div className="editor-actions"><button className="button button-secondary" onClick={() => addLayer("pattern")}><Plus size={14} /> Pattern Layer</button><button className="button button-secondary" onClick={() => addLayer("codec")}><Plus size={14} /> Codec Layer</button></div></div>
            {!currentLayers.length && <Empty>Добавьте pattern или codec Layer</Empty>}
            <div className="layer-editor-list">{currentLayers.map((layer, index) => <details className="layer-editor" key={`${index}-${layer.id}`} open={index === 0}>
              <summary><span className="mono">{layer.id}</span><Badge tone={layer.kind === "pattern" ? "info" : "violet"}>{layer.kind}</Badge><Badge tone="neutral">{layer.mode}</Badge><span className="mono">{typeof layer.source === "string" ? layer.source : `${layer.source.layer}${layer.source.path}`}</span></summary>
              <div className="form-grid layer-editor-fields">
                <label className="form-field">Layer ID<input value={layer.id} onChange={(event) => updateLayer(index, { id: event.target.value })} /></label>
                <label className="form-field">Тип<select value={layer.kind} onChange={(event) => { const kind = event.target.value as Layer["kind"]; updateLayer(index, { kind, composite: kind === "pattern" ? rootComposite || null : null, codec: kind === "codec" ? "json" : null }); }}><option value="pattern">pattern</option><option value="codec">codec</option></select></label>
                <label className="form-field">Mode<select value={layer.mode} onChange={(event) => updateLayer(index, { mode: event.target.value as Layer["mode"] })}><option value="fullmatch">fullmatch</option><option value="probe">probe</option></select></label>
                {layer.kind === "pattern" ? <label className="form-field">Composite<select value={layer.composite ?? ""} onChange={(event) => updateLayer(index, { composite: event.target.value })}><option value="">Выберите Composite</option>{composites.map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}</select></label> : <label className="form-field">Codec<select value={layer.codec ?? "json"} onChange={(event) => updateLayer(index, { codec: event.target.value as Layer["codec"] })}><option value="json">json</option><option value="kv">kv</option><option value="cef">cef</option><option value="csv">csv</option></select></label>}
                {typeof layer.source === "string" ? <label className="form-field form-field-wide">Источник<input value="$raw" readOnly /></label> : <>
                  <label className="form-field">Source Layer<select value={layer.source.layer} onChange={(event) => { if (typeof layer.source === "object") updateLayer(index, { source: { ...layer.source, layer: event.target.value } }); }}>{currentLayers.filter((item) => item.id !== layer.id).map((item) => <option key={item.id} value={item.id}>{item.id}</option>)}</select></label>
                  <label className="form-field">JSON Pointer внутри fields<input className="mono" value={layer.source.path} onChange={(event) => { if (typeof layer.source === "object") updateLayer(index, { source: { ...layer.source, path: event.target.value } }); }} placeholder="/$remainder или /field" /></label>
                </>}
              </div>
              {layer.kind === "codec" && <div className="layer-params"><h4>Codec params</h4>{Object.entries(layer.params).map(([key, value], paramIndex) => <div className="applicability-row" key={`${paramIndex}-${key}`}><input value={key} aria-label={`Имя параметра ${key}`} onChange={(event) => { const params = { ...layer.params }; delete params[key]; params[event.target.value] = value; updateLayer(index, { params }); }} placeholder="param" /><CodecParamValue name={key} value={value} onChange={(nextValue) => updateLayer(index, { params: { ...layer.params, [key]: nextValue } })} /><button className="icon-button" onClick={() => { const params = { ...layer.params }; delete params[key]; updateLayer(index, { params }); }} aria-label={`Удалить параметр ${key}`}><Trash2 size={14} /></button></div>)}<button className="button button-secondary" onClick={() => updateLayer(index, { params: { ...layer.params, [`param_${Object.keys(layer.params).length + 1}`]: "" } })}><Plus size={13} /> Параметр</button></div>}
              {index > 0 && <button className="text-button text-danger" onClick={() => setLayers(currentLayers.filter((_, layerIndex) => layerIndex !== index))}><Trash2 size={13} /> Удалить слой</button>}
            </details>)}</div>
          </Panel>
          <Panel>
            <div className="section-heading"><div><h2>Грамматика</h2><p>Выберите узел, измените его и сразу выполните</p></div><div className="editor-actions"><button className="button button-secondary" onClick={() => addComponent("literal")}><Plus size={14} /> Literal</button><button className="button button-secondary" onClick={() => addComponent("atom")}><Plus size={14} /> Atom</button><button className="button button-primary" onClick={() => addComponent("composite")}><Plus size={14} /> Composite</button></div></div>
            {!components.length && <Empty>Найдите компонент в библиотеке или создайте новый Composite</Empty>}
            {!!components.length && <div className="component-workbench">
              <div className="component-selector">{components.map((item) => <button key={`${item.kind}-${item.name}`} className={selectedName === item.name ? "component-selector-item component-selector-active" : "component-selector-item"} onClick={() => setSelectedName(item.name)}><Badge tone={item.kind === "literal" ? "success" : item.kind === "atom" ? "info" : "violet"}>{kindLabels[item.kind]}</Badge><span className="mono">{item.name || "Без имени"}</span>{existingNames.has(item.name) && <small>существующий</small>}</button>)}</div>
              {selected && <div className="selected-component-editor">
                <div className="form-grid">
                  <label className="form-field">Имя<input value={selected.name} disabled={existingNames.has(selected.name)} onChange={(event) => updateComponent(selected.name, { name: event.target.value.toUpperCase().replaceAll(" ", "_") })} /></label>
                  {selected.kind === "composite" && <label className="form-field">Syntax<select value={selected.syntax ?? "tree"} onChange={(event) => updateComponent(selected.name, { syntax: event.target.value })}><option value="tree">tree</option><option value="regex">regex</option></select></label>}
                  <label className="form-field form-field-wide">Описание<input value={selected.description} onChange={(event) => updateComponent(selected.name, { description: event.target.value })} /></label>
                  {selected.kind === "literal" ? <label className="form-field form-field-wide">Значения, по одному на строку<textarea rows={4} value={(selected.values ?? []).join("\n")} onChange={(event) => updateComponent(selected.name, { values: splitLines(event.target.value), positive_examples: splitLines(event.target.value) })} /></label> : <label className="form-field form-field-wide">{selected.kind === "composite" ? "Pattern / tree pattern" : "Regex"}<textarea className="code-input" rows={4} value={selected.pattern ?? ""} onChange={(event) => updateComponent(selected.name, { pattern: event.target.value })} placeholder={selected.kind === "composite" ? "%{IPV4:src_ip}%{SP}%{PORT:src_port}" : "[0-9]{1,5}"} /></label>}
                  <label className="form-field">Положительные примеры<textarea rows={3} value={selected.positive_examples.join("\n")} onChange={(event) => updateComponent(selected.name, { positive_examples: splitLines(event.target.value) })} /></label>
                  <label className="form-field">Отрицательные примеры<textarea rows={3} value={selected.negative_examples.join("\n")} onChange={(event) => updateComponent(selected.name, { negative_examples: splitLines(event.target.value) })} /></label>
                </div>
                <div className="editor-actions">{selected.name !== rootComposite && <button className="button button-secondary" disabled={busy || !selected.name} onClick={() => void insertByName(selected.name)}><Plus size={15} /> Вставить в grammar</button>}<button className="button button-primary" disabled={busy || !selected.name} onClick={() => execute("component")}><Play size={15} /> Выполнить {kindLabels[selected.kind]}</button>{!existingNames.has(selected.name) && <button className="button button-secondary" onClick={() => deleteNewComponent(selected)}><Trash2 size={15} /> Удалить новый</button>}</div>
              </div>}
            </div>}
            {!!composites.length && <div className="root-selector"><label className="form-field">Root Composite<select value={rootComposite} onChange={(event) => changeRootComposite(event.target.value)}><option value="">Не выбран</option>{composites.map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}</select></label></div>}
            {rootComposite && <div className="constructor-tree"><div className="parser-detail-caption">Дерево зависимостей</div><ComponentTree root={rootComposite} components={components} selected={selectedName} onSelect={setSelectedName} /></div>}
          </Panel>
          <Panel>
            <div className="section-heading"><div><h2>Поля результата · {fields.length}</h2><p>Выведены из captures; тип и обязательность меняются здесь</p></div><button className="button button-secondary" onClick={() => setFields((current) => [...current, newField(`field_${current.length + 1}`)])}><Plus size={14} /> Поле</button></div>
            {!fields.length && <Empty>Добавьте capture через %{"{NAME:field}"}</Empty>}
            {!!fields.length && <div className="table-scroll"><table className="schema-table constructor-fields"><thead><tr><th>Поле</th><th>Тип</th><th>Обязательное</th><th>Описание</th><th></th></tr></thead><tbody>{fields.map((field, index) => <tr key={field.name}><td className="mono">{field.name}</td><td><select value={field.type} onChange={(event) => setFields((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, type: event.target.value } : item))}><option value="string">string</option><option value="integer">integer</option><option value="ip">ip</option><option value="hex">hex</option><option value="timestamp">timestamp</option><option value="boolean">boolean</option><option value="json">json</option></select></td><td><input type="checkbox" checked={field.required} onChange={(event) => setFields((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, required: event.target.checked } : item))} aria-label={`Обязательное ${field.name}`} /></td><td><input value={field.description} onChange={(event) => setFields((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, description: event.target.value } : item))} /></td><td><button className="icon-button text-danger" onClick={() => setFields((current) => current.filter((_, itemIndex) => itemIndex !== index))} aria-label={`Удалить поле ${field.name}`}><Trash2 size={13} /></button></td></tr>)}</tbody></table></div>}
            <details className="constructor-applicability"><summary>Условия применения · {applicability.length}</summary>{applicability.map((condition, index) => <div className="applicability-row" key={index}><input value={condition.field} onChange={(event) => setApplicability((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, field: event.target.value } : item))} placeholder="field" /><input value={condition.equals ?? ""} onChange={(event) => setApplicability((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, equals: event.target.value, one_of: null, present: null } : item))} placeholder="equals" /><button className="icon-button" onClick={() => setApplicability((current) => current.filter((_, itemIndex) => itemIndex !== index))} aria-label="Удалить условие"><Trash2 size={14} /></button></div>)}<button className="button button-secondary" onClick={() => setApplicability((current) => [...current, { field: "", equals: "", one_of: null, present: null }])}><Plus size={14} /> Условие</button></details>
          </Panel>
          <Panel>
            <div className="section-heading"><div><h2>Evidence</h2><p>Добавляйте только проверенные примеры; произвольный тест остаётся отдельным</p></div></div>
            <button className="button button-secondary" disabled={!testRaw || !preview?.result.ok} onClick={() => setEvidence((current) => [...current, { raw: testRaw, expected: preview?.result.captures ?? {} }])}><Plus size={14} /> Добавить положительный пример</button>
            <div className="evidence-editor-list">{evidence.map((item, index) => <div className="evidence-editor-row" key={index}><div><code>{item.raw}</code><small>{Object.keys(item.expected).length} ожидаемых полей</small></div><button className="icon-button" onClick={() => setEvidence((current) => current.filter((_, itemIndex) => itemIndex !== index))} aria-label={`Удалить пример ${index + 1}`}><Trash2 size={14} /></button></div>)}</div>
            <label className="form-field">Отрицательные примеры, по одному на строку<textarea rows={4} value={negative.join("\n")} onChange={(event) => setNegative(splitLines(event.target.value))} /></label>
          </Panel>
          <Panel>
            <div className="editor-actions"><button className="button button-primary" disabled={busy} onClick={save}><Save size={15} /> {draftId ? "Сохранить рабочую копию" : "Создать draft"}</button><button className="button button-secondary" disabled={busy || !draftId} onClick={() => validate("components")}><ShieldCheck size={15} /> Компоненты</button><button className="button button-secondary" disabled={busy || !draftId} onClick={() => validate("release")}><ShieldCheck size={15} /> Release</button><button className="button button-primary" disabled={busy || !canPublish} onClick={publish}><Send size={15} /> Опубликовать</button></div>
            <p className="description publish-hint">Публикация доступна только после Release validation и выполнения именно текущей сохранённой версии.</p>
            {published && <div className="publish-result"><Badge tone={published.ok ? "success" : "danger"}>{published.ok ? `Опубликовано · release ${published.version}` : published.error}</Badge></div>}
          </Panel>
          {!!diff?.entries.length && <Panel><div className="section-heading"><div><h2>Изменения</h2><p>Добавлено {diff.counts.added ?? 0} · изменено {diff.counts.changed ?? 0} · удалено {diff.counts.removed ?? 0}</p></div></div><div className="changes-list">{diff.entries.map((entry) => <div className="change-row" key={`${entry.kind}-${entry.name}`}><Badge tone={entry.status === "added" ? "success" : entry.status === "removed" ? "danger" : "info"}>{statusLabels[entry.status]}</Badge><span>{entry.kind}</span><strong className="mono">{entry.name}</strong><span className="description">{definitionDescription(entry)}</span></div>)}</div></Panel>}
          {(componentValidation || releaseValidation) && <Panel><ValidationView title="Компоненты" result={componentValidation} /><ValidationView title="Release" result={releaseValidation} /></Panel>}
          </>}
        </div>
        <aside className="constructor-preview">
          <Panel>
            <div className="section-heading"><div><h2>Живое выполнение</h2><p>Без draft и записи в БД</p></div><Badge tone="info">preview</Badge></div>
            <label className="form-field">Строка для теста<textarea className="code-input" rows={9} value={testRaw} onChange={(event) => updateRaw(event.target.value)} placeholder="Вставьте RAW или вариант формата" /></label>
            <div className="editor-actions"><button className="button button-primary" disabled={busy || !selectedName} onClick={() => execute("component")}><Play size={15} /> Выбранный компонент</button><button className="button button-secondary" disabled={busy || !currentLayers.length} onClick={() => execute("parser")}><Play size={15} /> Весь parser</button></div>
            {busy && <Loading label="Выполняем без сохранения…" />}
            {previewWorkKey !== previewKey && preview && <Badge tone="danger">RAW или parser изменились — выполните снова</Badge>}
            {preview?.result && <div className="preview-result"><Badge tone={preview.result.ok ? "success" : "danger"}>{preview.result.ok ? "Совпало" : preview.result.error ?? "Не совпало"}</Badge>{previewRaw && <><h3>{previewCodec === "text" ? "Результат на исходной строке" : "Результат на тексте после codec"}</h3><div className="raw-preview"><mark>{previewRaw.slice(0, previewMatched.length)}</mark><span>{previewRaw.slice(previewMatched.length)}</span></div><div className="raw-preview-legend"><span><i className="raw-preview-covered" />Разобрано</span><span><i className="raw-preview-remaining" />Осталось</span></div></>}<h3>Captures</h3><CodeBlock>{JSON.stringify(preview.result.captures ?? {}, null, 2)}</CodeBlock>{!!preview.result.failing_path?.length && <div className="quality-note"><strong>Место сбоя</strong><p>{preview.result.failing_path.join(" → ")}</p></div>}</div>}
          </Panel>
        </aside>
      </div>
      <div className="library-overlay" hidden={!libraryOpen} role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setLibraryOpen(false); }}><aside className="library-drawer" role="dialog" aria-modal="true" aria-label="Библиотека и анализ"><div className="library-drawer-header"><div><strong>Сущности и анализ</strong><span>Найдите, проверьте и вставьте</span></div><button className="button button-secondary" onClick={() => setLibraryOpen(false)}>Закрыть</button></div><ComponentLibrary raw={testRaw} codec={inputCodec} path={inputPath} onInsertByName={insertByName} onFamily={selectFamily} onCreate={createFromLibrary} /></aside></div>
      <AdvisorChat raw={testRaw} work={payload()} onInsert={insertByName} onWork={applyAgentWork} onDraft={openAgentDraft} />
    </>
  );
}
