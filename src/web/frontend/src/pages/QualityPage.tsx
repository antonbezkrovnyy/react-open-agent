import { AlertTriangle, CheckCircle2, ShieldCheck } from "lucide-react";
import { useApi } from "../api";
import type { Overview, Quality } from "../types";
import { Badge, Empty, ErrorState, formatNumber, Loading, PageHeader, Panel, Stat } from "../ui";

const checks = [
  { key: "residual", label: "Непустой остаток", hint: "Часть RAW не разобрана" },
  { key: "empty_captures", label: "Пустой результат", hint: "Нет ни одного поля" },
  { key: "empty_values", label: "Пустые значения", hint: "Поле есть, значения нет" },
  { key: "not_in_raw", label: "Значения вне RAW", hint: "Выдуманное или преобразованное без правила значение" },
  { key: "missing_required", label: "Нет обязательных полей", hint: "Нарушен ParserDefinition.required_fields" },
  { key: "undocumented", label: "Поле вне схемы", hint: "Capture не описан в RecordSchema" },
  { key: "conditional_missing", label: "Нет условных полей", hint: "Не выполнено required_when" },
  { key: "static_mismatch", label: "Неверное статическое значение", hint: "Значение отличается от RecordSchema.value" },
  { key: "forbidden_field", label: "Запрещённые поля", hint: "Не выполнено allowed_when" },
  { key: "type_errors", label: "Ошибки типов", hint: "Значение не соответствует типу поля" },
] as const;

export default function QualityPage({ overview }: { overview: Overview }) {
  const quality = useApi<Quality>("/api/quality");
  const totals = quality.data?.totals ?? overview.quality;
  return (
    <>
      <PageHeader
        eyebrow="ПРОВЕРКА ПОЛОЖИТЕЛЬНЫХ EVIDENCE"
        title="Качество данных"
        description="Конкретные дефекты ожидаемых captures в опубликованных парсерах. Отрицательные примеры здесь не считаются ошибками: их назначение — гарантировать отсутствие совпадения."
        actions={<Badge tone={totals.issues ? "danger" : "success"}>{totals.issues ? `${totals.issues} проблем` : "Проблем не найдено"}</Badge>}
      />
      <div className="stats-grid quality-stats">
        <Stat label="Проверено примеров" value={formatNumber(totals.events)} icon={<ShieldCheck size={21} />} hint="Только положительные Evidence" />
        <Stat label="Всего проблем" value={totals.issues} hint="Один пример может содержать несколько" icon={<AlertTriangle size={21} />} />
        <Stat label="Парсеров проверено" value={quality.data?.parsers.length ?? overview.parsers} hint={`${overview.evidence_total} примеров всего, включая отрицательные`} icon={<CheckCircle2 size={21} />} />
      </div>
      {quality.loading && <Loading />}
      {quality.error && <ErrorState message={quality.error} retry={quality.reload} />}
      <Panel className="table-panel">
        <div className="section-heading"><div><h2>Конкретные проблемы</h2><p>{quality.data?.issues.length ? `Показаны первые ${quality.data.issues.length} проблем с указанием поля и исходной строки` : "Ошибки появятся здесь с точным местом в данных"}</p></div></div>
        {quality.data && !quality.data.issues.length && <Empty>Все положительные Evidence прошли проверки</Empty>}
        {!!quality.data?.issues.length && <div className="table-scroll"><table className="schema-table quality-issues-table"><thead><tr><th>Пример</th><th>Проверка</th><th>Парсер</th><th>Поле</th><th>Исходная строка</th></tr></thead><tbody>
          {quality.data.issues.map((issue, index) => <tr key={`${issue.line}-${issue.kind}-${issue.field}-${index}`}><td>#{issue.line}</td><td><Badge tone="danger">{checks.find((check) => check.key === issue.kind)?.label ?? issue.kind}</Badge><span className="field-description">{issue.kind}</span></td><td className="mono">{issue.parser_id}</td><td>{issue.field ?? "—"}</td><td><code className="raw-cell">{issue.raw}</code></td></tr>)}
        </tbody></table></div>}
      </Panel>
      <div className="overview-grid">
        <Panel>
          <div className="section-heading"><div><h2>Метрики проверок</h2><p>Что именно проверяется и сколько нарушений найдено</p></div></div>
          <div className="checks-list">
            {checks.map(({ key, label, hint }) => {
              const value = quality.data?.by_kind[key] ?? totals[key] ?? 0;
              return <div className="check-row" key={key}><span><strong>{label}</strong><small>{hint}</small></span><Badge tone={value ? "danger" : "success"}>{value}</Badge></div>;
            })}
          </div>
        </Panel>
        <Panel>
          <div className="section-heading"><div><h2>Стабильность схемы</h2><p>Число разных наборов полей среди положительных примеров парсера</p></div></div>
          <div className="table-scroll">
            <table className="schema-table">
              <thead><tr><th>Парсер</th><th>Примеров</th><th>Наборы полей</th></tr></thead>
              <tbody>{quality.data?.parsers.map((parser) => (
                <tr key={parser.parser_id}><td><strong>{parser.title}</strong><span className="field-description mono">{parser.parser_id}</span></td><td>{formatNumber(parser.count)}</td><td><Badge tone={parser.keysets === 1 ? "success" : "info"}>{parser.keysets}</Badge></td></tr>
              ))}</tbody>
            </table>
          </div>
        </Panel>
      </div>
      <Panel className="quality-note">
        <strong>Граница этих метрик</strong>
        <p>Ноль проблем подтверждает согласованность ParserDefinition, RecordSchema и ожидаемых captures. Это не независимая проверка смысла: для неё нужен вручную размеченный golden dataset и новые строки формата.</p>
      </Panel>
    </>
  );
}
