import { useEffect, useState } from "react";
import { GitBranch, History } from "lucide-react";
import { get, useApi } from "../api";
import type { DiffEntry, DiffResult, ParserItem, ReleaseSummary } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel } from "../ui";

type ReleaseDetail = ReleaseSummary & {
  snapshot: {
    parsers: ParserItem[];
    literals: { name: string }[];
    atoms: { name: string }[];
    composites: { name: string }[];
    family_descriptions: Record<string, string>;
  };
};

const statusLabels = { added: "добавлено", removed: "удалено", changed: "изменено" };
const kindLabels: Record<string, string> = { parser: "Parser", literal: "Literal", atom: "Atom", composite: "Composite" };

function DiffEntryRow({ entry }: { entry: DiffEntry }) {
  return (
    <tr>
      <td><Badge tone={entry.status === "added" ? "success" : entry.status === "removed" ? "danger" : "info"}>{statusLabels[entry.status]}</Badge></td>
      <td>{kindLabels[entry.kind] ?? entry.kind}</td>
      <td><strong className="mono">{entry.name}</strong></td>
      <td>
        {entry.status === "changed" ? (
          <details>
            <summary>Сравнить до и после</summary>
            <div className="diff-columns">
              <div><h4>Было</h4><CodeBlock>{JSON.stringify(entry.before, null, 2)}</CodeBlock></div>
              <div><h4>Стало</h4><CodeBlock>{JSON.stringify(entry.after, null, 2)}</CodeBlock></div>
            </div>
          </details>
        ) : (
          <details><summary>Показать определение</summary><CodeBlock>{JSON.stringify(entry.after ?? entry.before, null, 2)}</CodeBlock></details>
        )}
      </td>
    </tr>
  );
}

export default function ReleasesPage() {
  const releases = useApi<{ items: ReleaseSummary[] }>("/api/releases");
  const [selected, setSelected] = useState<number | null>(null);
  const [detail, setDetail] = useState<ReleaseDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [diff, setDiff] = useState<DiffResult | null>(null);
  const [tab, setTab] = useState<"detail" | "diff">("diff");

  useEffect(() => {
    if (selected === null && releases.data?.items.length) {
      setSelected(releases.data.items.find((item) => item.active)?.version ?? releases.data.items[0].version);
    }
  }, [releases.data, selected]);

  useEffect(() => {
    if (!selected) return;
    let active = true;
    setDetailLoading(true);
    setDetailError(null);
    setDetail(null);
    setDiff(null);
    Promise.all([
      get<ReleaseDetail>(`/api/releases/${selected}`),
      get<DiffResult>(`/api/releases/${selected}/diff`),
    ])
      .then(([releaseDetail, releaseDiff]) => {
        if (!active) return;
        setDetail(releaseDetail);
        setDiff(releaseDiff);
      })
      .catch((reason) => {
        if (active) setDetailError(reason instanceof Error ? reason.message : String(reason));
      })
      .finally(() => {
        if (active) setDetailLoading(false);
      });
    return () => { active = false; };
  }, [selected]);

  return (
    <>
      <PageHeader
        eyebrow="ЖИЗНЕННЫЙ ЦИКЛ РЕЛИЗОВ"
        title="История публикаций"
        description="Каждый релиз — неизменяемый снимок всего Registry. Можно посмотреть состав версии и точные отличия от предыдущей."
        actions={<Badge tone="info"><History size={15} /> {releases.data?.items.length ?? 0} релизов</Badge>}
      />
      <Panel className="table-panel">
        <div className="section-heading"><div><h2>Релизы</h2><p>Выберите версию — под таблицей откроются её изменения</p></div></div>
        {releases.loading && <Loading />}
        {releases.error && <ErrorState message={releases.error} retry={releases.reload} />}
        {releases.data?.items.length === 0 && <Empty />}
        {!!releases.data?.items.length && (
          <div className="table-scroll">
            <table className="schema-table">
              <thead><tr><th>Релиз</th><th>Статус</th><th>Создан</th><th>Парсеры</th><th>Литералы</th><th>Атомы</th><th>Композиты</th></tr></thead>
              <tbody>
                {releases.data.items.map((release) => (
                  <tr key={release.version} onClick={() => setSelected(release.version)} className={selected === release.version ? "selected-row clickable-row" : "clickable-row"}>
                    <td><GitBranch size={14} /> <strong>{release.version}</strong></td>
                    <td><Badge tone={release.active ? "success" : "neutral"}>{release.active ? "активный" : "архивный"}</Badge></td>
                    <td>{new Date(release.created_at).toLocaleString("ru-RU")}</td>
                    <td>{release.parsers}</td><td>{release.literals}</td><td>{release.atoms}</td><td>{release.composites}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      {selected && (
        <Panel>
          <div className="section-heading">
            <div><h2>Релиз {selected}</h2><p>{tab === "diff" ? `Изменения относительно релиза ${selected - 1}` : "Все сущности, сохранённые в этом снимке"}</p></div>
            <div className="tab-list">
              <button className={tab === "diff" ? "tab tab-active" : "tab"} onClick={() => setTab("diff")}>Изменения</button>
              <button className={tab === "detail" ? "tab tab-active" : "tab"} onClick={() => setTab("detail")}>Состав</button>
            </div>
          </div>
          {detailLoading && <Loading />}
          {detailError && <ErrorState message={detailError} />}
          {tab === "diff" && diff && (
            <>
              <div className="summary-badges diff-summary">
                <Badge tone="success">добавлено: {diff.counts.added ?? 0}</Badge>
                <Badge tone="info">изменено: {diff.counts.changed ?? 0}</Badge>
                <Badge tone="danger">удалено: {diff.counts.removed ?? 0}</Badge>
              </div>
              {!diff.entries.length && <Empty>{selected === 1 ? "Первый релиз: предыдущей версии для сравнения нет" : "Отличий от предыдущего релиза нет"}</Empty>}
              {!!diff.entries.length && <div className="table-scroll"><table className="schema-table diff-table"><thead><tr><th>Изменение</th><th>Тип</th><th>Сущность</th><th>Определение</th></tr></thead><tbody>{diff.entries.map((entry) => <DiffEntryRow key={`${entry.kind}-${entry.name}`} entry={entry} />)}</tbody></table></div>}
            </>
          )}
          {tab === "detail" && detail && (
            <div className="release-composition">
              <section><h3>Парсеры · {detail.snapshot.parsers.length}</h3><div className="chip-list">{detail.snapshot.parsers.map((parser) => <span className="chip" key={parser.parser_id}>{parser.parser_id}</span>)}</div></section>
              <section><h3>Литералы · {detail.snapshot.literals.length}</h3><div className="chip-list">{detail.snapshot.literals.map((item) => <span className="chip" key={item.name}>{item.name}</span>)}</div></section>
              <section><h3>Атомы · {detail.snapshot.atoms.length}</h3><div className="chip-list">{detail.snapshot.atoms.map((item) => <span className="chip" key={item.name}>{item.name}</span>)}</div></section>
              <section><h3>Композиты · {detail.snapshot.composites.length}</h3><div className="chip-list">{detail.snapshot.composites.map((item) => <span className="chip" key={item.name}>{item.name}</span>)}</div></section>
              <details><summary>Описания семейств</summary><CodeBlock>{JSON.stringify(detail.snapshot.family_descriptions, null, 2)}</CodeBlock></details>
            </div>
          )}
        </Panel>
      )}
    </>
  );
}
