import { useEffect, useState } from "react";
import { GitBranch, History } from "lucide-react";
import { get, useApi } from "../api";
import type { NormalizationDiff, NormalizationRelease } from "../types";
import { Badge, CodeBlock, Empty, ErrorState, Loading, PageHeader, Panel } from "../ui";

const kindLabels: Record<string, string> = { normalization_field: "Field", value_set: "ValueSet", lookup: "Lookup", transform: "Transform", normalization_component: "Component", normalization_profile: "Profile" };

export default function NormalizationReleasesPage() {
  const releases = useApi<{ items: NormalizationRelease[] }>("/api/normalization/releases");
  const [selected, setSelected] = useState<number | null>(null);
  const [detail, setDetail] = useState<NormalizationRelease | null>(null);
  const [diff, setDiff] = useState<NormalizationDiff | null>(null);
  const [tab, setTab] = useState<"diff" | "detail">("diff");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (selected === null && releases.data?.items.length) setSelected((releases.data.items.find((item) => item.active) ?? releases.data.items[0]).version);
  }, [releases.data, selected]);

  useEffect(() => {
    if (selected === null) return;
    let active = true;
    setDetail(null);
    setDiff(null);
    setError(null);
    Promise.all([get<NormalizationRelease>(`/api/normalization/releases/${selected}`), get<NormalizationDiff>(`/api/normalization/releases/${selected}/diff`)])
      .then(([release, difference]) => { if (active) { setDetail(release); setDiff(difference); } })
      .catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : String(reason)); });
    return () => { active = false; };
  }, [selected]);

  return <>
    <PageHeader eyebrow="IMMUTABLE NORMALIZATION SNAPSHOTS" title="Normalization releases" description="Независимая история Fields, ValueSet, Lookup, Transform, Components и Profiles. Parser release указан только как pin." actions={<Badge tone="info"><History size={15} /> {releases.data?.items.length ?? 0} releases</Badge>} />
    <Panel className="table-panel"><div className="section-heading"><div><h2>Опубликованные снимки</h2><p>Выберите release для состава и before/after diff</p></div></div>{releases.loading && <Loading />}{releases.error && <ErrorState message={releases.error} retry={releases.reload} />}{releases.data?.items.length === 0 && <Empty>Normalization releases отсутствуют</Empty>}{!!releases.data?.items.length && <div className="table-scroll"><table className="schema-table"><thead><tr><th>Release</th><th>Статус</th><th>Создан</th><th>Parser pin</th><th>Fields</th><th>Profiles</th></tr></thead><tbody>{releases.data.items.map((release) => <tr key={release.version} className={selected === release.version ? "selected-row clickable-row" : "clickable-row"} onClick={() => setSelected(release.version)}><td><GitBranch size={14} /> <strong>R{release.version}</strong></td><td><Badge tone={release.active ? "success" : "neutral"}>{release.active ? "активный" : "архивный"}</Badge></td><td>{new Date(release.created_at).toLocaleString("ru-RU")}</td><td>R{release.parser_release}</td><td>{release.normalization_fields ?? "—"}</td><td>{release.normalization_profiles ?? "—"}</td></tr>)}</tbody></table></div>}</Panel>
    {selected !== null && <Panel><div className="section-heading"><div><h2>Release {selected}</h2><p>{tab === "diff" ? `Изменения относительно R${selected - 1}` : "Полный immutable NormalizationSnapshot"}</p></div><div className="tab-list"><button className={tab === "diff" ? "tab tab-active" : "tab"} onClick={() => setTab("diff")}>Изменения</button><button className={tab === "detail" ? "tab tab-active" : "tab"} onClick={() => setTab("detail")}>Состав</button></div></div>{!detail && !error && <Loading />}{error && <ErrorState message={error} />}{tab === "diff" && diff && <><div className="summary-badges diff-summary"><Badge tone="success">добавлено: {diff.counts.added ?? 0}</Badge><Badge tone="info">изменено: {diff.counts.changed ?? 0}</Badge><Badge tone="danger">удалено: {diff.counts.removed ?? 0}</Badge></div>{!diff.entries.length && <Empty>Отличий от предыдущего release нет</Empty>}{!!diff.entries.length && <div className="table-scroll"><table className="schema-table diff-table"><thead><tr><th>Статус</th><th>Тип</th><th>Имя</th><th>Before / after</th></tr></thead><tbody>{diff.entries.map((entry) => <tr key={`${entry.kind}-${entry.name}`}><td><Badge tone={entry.status === "added" ? "success" : entry.status === "removed" ? "danger" : "info"}>{entry.status}</Badge></td><td>{kindLabels[entry.kind] ?? entry.kind}</td><td className="mono">{entry.name}</td><td><details><summary>Показать определения</summary><div className="diff-columns"><CodeBlock>{JSON.stringify(entry.before, null, 2)}</CodeBlock><CodeBlock>{JSON.stringify(entry.after, null, 2)}</CodeBlock></div></details></td></tr>)}</tbody></table></div>}</>}{tab === "detail" && detail?.snapshot && <div className="release-composition"><section><h3>Fields · {detail.snapshot.normalization_fields.length}</h3><div className="chip-list">{detail.snapshot.normalization_fields.map((item) => <span className="chip" key={String(item.name)}>{String(item.name)}</span>)}</div></section><section><h3>Profiles · {detail.snapshot.normalization_profiles.length}</h3><div className="chip-list">{detail.snapshot.normalization_profiles.map((item) => <span className="chip" key={String(item.parser_id)}>{String(item.parser_id)}</span>)}</div></section><details><summary>Полный snapshot JSON</summary><CodeBlock>{JSON.stringify(detail.snapshot, null, 2)}</CodeBlock></details></div>}</Panel>}
  </>;
}
