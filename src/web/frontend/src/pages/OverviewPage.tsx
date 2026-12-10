import { ArrowRight, Boxes, Database, FilePlus2, FileText, GitBranch, ShieldCheck } from "lucide-react";
import type { DiffEntry, Overview } from "../types";
import { Badge, PageHeader, Panel, Stat } from "../ui";

type Props = {
  overview: Overview;
  navigate: (page: string) => void;
};

const statusLabels = { added: "Добавлен", removed: "Удалён", changed: "Изменён" };
const kindLabels: Record<string, string> = { parser: "Парсер", literal: "Литерал", atom: "Атом", composite: "Композит" };

function definitionDescription(entry: DiffEntry) {
  const definition = entry.after ?? entry.before;
  if (definition && typeof definition === "object" && "description" in definition) {
    const description = (definition as { description?: unknown }).description;
    if (typeof description === "string" && description.trim()) return description;
  }
  return "Описание не задано";
}

export default function OverviewPage({ overview, navigate }: Props) {
  const componentCount = overview.literals + overview.atoms + overview.composites;
  const negativeCount = overview.evidence_total - overview.quality.events;
  return (
    <>
      <PageHeader
        eyebrow={`АКТИВНЫЙ РЕЛИЗ ${overview.release}`}
        title="Работа с реестром"
        description="Что уже опубликовано, что изменилось в последнем релизе и какие черновики ещё не завершены."
        actions={<button className="button button-secondary" onClick={() => navigate("events")}><FileText size={16} /> Открыть примеры</button>}
      />
      <div className="stats-grid">
        <Stat label="Активный релиз" value={overview.release} hint="Опубликованный снимок Registry" icon={<GitBranch size={21} />} onClick={() => navigate("releases")} />
        <Stat label="Парсеры" value={overview.parsers} hint={`${overview.families} семейства`} icon={<Database size={21} />} onClick={() => navigate("parsers")} />
        <Stat label="Компоненты" value={componentCount} hint={`${overview.literals} литералов · ${overview.atoms} атомов · ${overview.composites} композитов`} icon={<Boxes size={21} />} onClick={() => navigate("components/composites")} />
        <Stat label="Примеры для проверки" value={overview.evidence_total} hint={`${overview.quality.events} положительных · ${negativeCount} отрицательных`} icon={<FileText size={21} />} onClick={() => navigate("events")} />
        <Stat label="Ошибки в примерах" value={overview.quality.issues} hint="Проверка положительных Evidence" icon={<ShieldCheck size={21} />} onClick={() => navigate("quality")} />
        <Stat label="Незавершённые черновики" value={overview.drafts_count} hint="Не влияют на активный релиз" icon={<FilePlus2 size={21} />} onClick={() => navigate("parsers")} />
      </div>
      <Panel>
        <div className="section-heading">
          <div><h2>Что изменилось в релизе {overview.release}</h2><p>Отличия активного релиза от релиза {Math.max(0, overview.release - 1)}</p></div>
          <button className="text-button" onClick={() => navigate("releases")}>Полный diff <ArrowRight size={15} /></button>
        </div>
        {!overview.recent_changes.length && <p className="description">Пока нет изменений относительно предыдущего релиза.</p>}
        {!!overview.recent_changes.length && <div className="table-scroll"><table className="schema-table overview-changes-table"><thead><tr><th>Изменение</th><th>Сущность</th><th>Имя</th><th>Описание</th></tr></thead><tbody>
          {overview.recent_changes.map((entry) => <tr key={`${entry.kind}-${entry.name}-${entry.status}`} onClick={() => navigate(entry.kind === "parser" ? `parsers/${entry.name}` : `components/${entry.kind}s/${entry.name}`)} className="clickable-row">
            <td><Badge tone={entry.status === "added" ? "success" : entry.status === "removed" ? "danger" : "info"}>{statusLabels[entry.status]}</Badge></td>
            <td>{kindLabels[entry.kind] ?? entry.kind}</td>
            <td><strong className="mono">{entry.name}</strong></td>
            <td className="description-cell">{definitionDescription(entry)}</td>
          </tr>)}
        </tbody></table></div>}
      </Panel>
      <div className="overview-grid">
        <Panel>
          <div className="section-heading"><div><h2>Последние публикации</h2><p>Состав неизменяемых снимков Registry</p></div><button className="text-button" onClick={() => navigate("releases")}>Все релизы <ArrowRight size={15} /></button></div>
          <div className="table-scroll"><table className="schema-table"><thead><tr><th>Релиз</th><th>Статус</th><th>Парсеры</th><th>Литералы</th><th>Атомы</th><th>Композиты</th></tr></thead><tbody>
            {overview.recent_releases.map((release) => <tr key={release.version} onClick={() => navigate("releases")} className="clickable-row"><td><strong>{release.version}</strong></td><td><Badge tone={release.active ? "success" : "neutral"}>{release.active ? "активный" : "архивный"}</Badge></td><td>{release.parsers}</td><td>{release.literals}</td><td>{release.atoms}</td><td>{release.composites}</td></tr>)}
          </tbody></table></div>
        </Panel>
        <Panel>
          <div className="section-heading"><div><h2>Незавершённая работа</h2><p>Черновики можно проверить и опубликовать отдельным релизом</p></div></div>
          <p className="description overview-draft-text">{overview.drafts_count ? `${overview.drafts_count} черновиков ожидают проверки или публикации. Активный релиз ${overview.release} они не изменяют.` : "Нет активных черновиков. Можно создать новый парсер в редакторе."}</p>
          <button className="button button-secondary" onClick={() => navigate("parsers")}>Открыть черновики</button>
        </Panel>
      </div>
    </>
  );
}
