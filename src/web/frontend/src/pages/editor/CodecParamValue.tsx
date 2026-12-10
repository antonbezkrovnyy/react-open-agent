const booleanCodecParams = new Set(["doublequote", "skipinitialspace", "strict", "strip_keys", "strip_values", "allow_positionals", "allow_empty_keys", "allow_empty_fields", "allow_empty_values"]);
const integerCodecParams = new Set(["expected_columns", "expected_pairs", "max_depth", "max_fields"]);

export function CodecParamValue({ name, value, onChange }: { name: string; value: unknown; onChange: (value: unknown) => void }) {
  if (booleanCodecParams.has(name)) return <input type="checkbox" checked={value === true || value === "true"} onChange={(event) => onChange(event.target.checked)} aria-label={`Значение параметра ${name}`} />;
  if (integerCodecParams.has(name)) return <input type="number" min={1} step={1} value={typeof value === "number" ? value : String(value)} onChange={(event) => onChange(event.target.value === "" ? "" : Number(event.target.value))} aria-label={`Значение параметра ${name}`} />;
  if (name === "duplicate_policy") return <select value={String(value)} onChange={(event) => onChange(event.target.value)} aria-label={`Значение параметра ${name}`}><option value="error">error</option><option value="first">first</option><option value="last">last</option></select>;
  if (name === "field_names" || name === "positional_names") return <input value={typeof value === "string" ? value : JSON.stringify(value)} onChange={(event) => { try { onChange(JSON.parse(event.target.value)); } catch { onChange(event.target.value); } }} placeholder={name === "field_names" ? '["field_1","field_2"]' : '{"1":"field_1"}'} aria-label={`Значение параметра ${name}`} />;
  return <input value={typeof value === "string" ? value : JSON.stringify(value)} onChange={(event) => onChange(event.target.value)} placeholder="value" aria-label={`Значение параметра ${name}`} />;
}
