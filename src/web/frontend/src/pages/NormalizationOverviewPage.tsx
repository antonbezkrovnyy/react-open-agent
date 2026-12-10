import { ArrowRight, Boxes, Database, FileCheck2, FileText, GitBranch, History, ListChecks, MessageSquareWarning } from "lucide-react";
import { useApi } from "../api";
import type { NormalizationOverview, NormalizationRelease } from "../types";
import { Badge, Empty, ErrorState, Loading, PageHeader, Panel, Stat } from "../ui";

export default function NormalizationOverviewPage({ overview, navigate }: { overview: NormalizationOverview; navigate: (page: string) => void }) {
  const releases = useApi<{ items: NormalizationRelease[] }>("/api/normalization/releases");
  return <>
    <PageHeader
      eyebrow={`NORMALIZATION RELEASE ${overview.release} · PARSER RELEASE ${overview.parser_release}`}
      title="Normalizer Registry"
      description="Семантические поля, typed mappings, ValueSet, Lookup, Transform и lineage поверх неизменяемого Parser output."
      actions={<button className="button button-primary" onClick={() => navigate("normalization")}><FileCheck2 size={16} /> Открыть workspace</button>}
    />
    <div className="stats-grid">
      <Stat label="Активный релиз" value={overview.release} hint="Независимый Normalization Registry" icon={<GitBranch size={21} />} onClick={() => navigate("normalization-releases")} />
      <Stat label="Профили" value={overview.normalization_profiles} hint={`${overview.research_queue} missing/stale в очереди`} icon={<ListChecks size={21} />} onClick={() => navigate("normalization")} />
      <Stat label="Поля" value={overview.normalization_fields} hint={`${overview.value_sets} ValueSet · ${overview.lookups} Lookup · ${overview.transforms} Transform`} icon={<Database size={21} />} onClick={() => navigate("normalization-registry")} />
      <Stat label="Components" value={overview.normalization_components} hint="Typed reusable normalization rule groups" icon={<Boxes size={21} />} onClick={() => navigate("normalization-registry")} />
      <Stat label="Собственные Evidence" value={overview.evidence} hint="RAW, captures, trace, context и schema pins" icon={<FileText size={21} />} onClick={() => navigate("normalization-evidence")} />
      <Stat label="Research" value={overview.research} hint={`${overview.open_feedback} открытых Feedback`} icon={<History size={21} />} onClick={() => navigate("normalization-research")} />
    </div>
    <div className="overview-grid">
      <Panel>
        <div className="section-heading"><div><h2>Последние Normalization releases</h2><p>Parser releases не изменяются публикацией Normalizer</p></div><button className="text-button" onClick={() => navigate("normalization-releases")}>Все релизы <ArrowRight size={15} /></button></div>
        {releases.loading && <Loading />}
        {releases.error && <ErrorState message={releases.error} retry={releases.reload} />}
        {releases.data?.items.length === 0 && <Empty>Пока нет опубликованных Normalization releases</Empty>}
        {!!releases.data?.items.length && <div className="table-scroll"><table className="schema-table"><thead><tr><th>Release</th><th>Статус</th><th>Parser pin</th><th>Поля</th><th>Профили</th></tr></thead><tbody>{releases.data.items.slice(0, 6).map((release) => <tr key={release.version} className="clickable-row" onClick={() => navigate("normalization-releases")}><td><strong>R{release.version}</strong></td><td><Badge tone={release.active ? "success" : "neutral"}>{release.active ? "активный" : "архивный"}</Badge></td><td>{release.parser_release}</td><td>{release.normalization_fields ?? "—"}</td><td>{release.normalization_profiles ?? "—"}</td></tr>)}</tbody></table></div>}
      </Panel>
      <Panel>
        <div className="section-heading"><div><h2>Рабочий контур</h2><p>Preview → typed validation → draft → diff → publish</p></div><MessageSquareWarning size={20} /></div>
        <ol className="doc-steps">
          <li><strong>Выберите Parser и Evidence</strong><span>Normalizer читает captures и output contract, но не grammar и не `$raw`.</span></li>
          <li><strong>Проверьте normalized fields и lineage</strong><span>Multi-capture источники, типы и unused captures видны отдельно.</span></li>
          <li><strong>Опубликуйте независимый release</strong><span>{overview.drafts_count} активных drafts ожидают проверки.</span></li>
        </ol>
      </Panel>
    </div>
  </>;
}
