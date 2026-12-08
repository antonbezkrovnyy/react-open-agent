import type { ValidationResult } from "../../types";
import { Badge } from "../../ui";

export function ValidationView({ title, result }: { title: string; result: ValidationResult | null }) {
  if (!result) return null;
  return <div className="validation-result"><h3>{title} <Badge tone={result.ok ? "success" : "danger"}>{result.ok ? "ОК" : `${result.issues.length} проблем`}</Badge></h3>{!!result.issues.length && <ul>{result.issues.map((issue, index) => <li key={index}><strong>{issue.kind}</strong> · {issue.error}{(issue.name || issue.parser_id || issue.field) && <div className="mono">{issue.name || issue.parser_id || issue.field}</div>}{issue.failing_path && <div>Путь: {issue.failing_path.join(" → ")}</div>}{issue.remaining_input && <div>Остаток: {issue.remaining_input}</div>}</li>)}</ul>}</div>;
}
