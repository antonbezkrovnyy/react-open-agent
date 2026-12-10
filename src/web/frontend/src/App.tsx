import { Fragment, useEffect, useState } from "react";
import { Activity, BookOpen, Boxes, Database, FileText, GitBranch, History, Layers3, MessageSquareWarning, Moon, Play, ShieldCheck, SquarePen } from "lucide-react";
import OverviewPage from "./pages/OverviewPage";
import EventsPage from "./pages/EventsPage";
import ParsersPage from "./pages/ParsersPage";
import ComponentsPage from "./pages/ComponentsPage";
import QualityPage from "./pages/QualityPage";
import EditorPage from "./pages/EditorPage";
import DocumentationPage from "./pages/DocumentationPage";
import DreamPage from "./pages/DreamPage";
import ReleasesPage from "./pages/ReleasesPage";
import KnowledgePage from "./pages/KnowledgePage";
import ConnectionDialog from "./pages/ConnectionDialog";
import RawDialog from "./pages/RawDialog";
import EventDrawer from "./pages/EventDrawer";
import FeedbackPage from "./pages/FeedbackPage";
import NormalizationOverviewPage from "./pages/NormalizationOverviewPage";
import NormalizationWorkspacePage from "./pages/NormalizationWorkspacePage";
import NormalizationEvidencePage from "./pages/NormalizationEvidencePage";
import NormalizationRegistryPage from "./pages/NormalizationRegistryPage";
import NormalizationReleasesPage from "./pages/NormalizationReleasesPage";
import NormalizationResearchPage from "./pages/NormalizationResearchPage";
import NormalizationRequirementsPage from "./pages/NormalizationRequirementsPage";
import NormalizationDreamPage from "./pages/NormalizationDreamPage";
import { useApi } from "./api";
import { liveInterval, setLiveInterval, type LiveInterval } from "./live";
import type { NormalizationOverview, Overview } from "./types";
import { ErrorState, Loading } from "./ui";

const pages = [
  { id: "overview", group: "PARSER REGISTRY", label: "Обзор", icon: Activity },
  { id: "events", group: "PARSER REGISTRY", label: "Примеры", icon: FileText },
  { id: "editor", group: "PARSER REGISTRY", label: "Редактор", icon: SquarePen },
  { id: "parsers", group: "PARSER REGISTRY", label: "Парсеры", icon: Layers3 },
  { id: "components", group: "PARSER REGISTRY", label: "Компоненты", icon: Boxes },
  { id: "releases", group: "PARSER REGISTRY", label: "Релизы", icon: GitBranch },
  { id: "knowledge", group: "PARSER REGISTRY", label: "Исследования", icon: History },
  { id: "quality", group: "PARSER REGISTRY", label: "Качество", icon: ShieldCheck },
  { id: "dream", group: "PARSER REGISTRY", label: "Dream", icon: Moon },
  { id: "parser-feedback", group: "PARSER REGISTRY", label: "Feedback", icon: MessageSquareWarning },
  { id: "normalization-overview", group: "NORMALIZATION REGISTRY", label: "Обзор", icon: Activity },
  { id: "normalization", group: "NORMALIZATION REGISTRY", label: "Workspace", icon: SquarePen },
  { id: "normalization-evidence", group: "NORMALIZATION REGISTRY", label: "Evidence", icon: FileText },
  { id: "normalization-registry", group: "NORMALIZATION REGISTRY", label: "Field Registry", icon: Boxes },
  { id: "normalization-releases", group: "NORMALIZATION REGISTRY", label: "Релизы", icon: GitBranch },
  { id: "normalization-research", group: "NORMALIZATION REGISTRY", label: "Исследования", icon: History },
  { id: "normalization-requirements", group: "NORMALIZATION REGISTRY", label: "Requirements", icon: ShieldCheck },
  { id: "normalization-dream", group: "NORMALIZATION REGISTRY", label: "Dream", icon: Moon },
  { id: "normalization-feedback", group: "NORMALIZATION REGISTRY", label: "Feedback", icon: MessageSquareWarning },
  { id: "docs", group: "СИСТЕМА", label: "Документация", icon: BookOpen },
];

function currentPage() {
  const hash = window.location.hash.replace("#", "").split("/")[0];
  if (hash === "draft") return "editor";
  if (hash === "normalization-draft") return "normalization";
  return pages.some((page) => page.id === hash) ? hash : "overview";
}

export default function App() {
  const [page, setPage] = useState(currentPage);
  const [route, setRoute] = useState(window.location.hash);
  const [eventLine, setEventLine] = useState<number | null>(null);
  const [connectionOpen, setConnectionOpen] = useState(false);
  const [live, setLive] = useState<LiveInterval>(liveInterval);
  const [rawOpen, setRawOpen] = useState(false);
  const [editorRaw, setEditorRaw] = useState<string | undefined>();
  const overview = useApi<Overview>("/api/overview");
  const normalizationOverview = useApi<NormalizationOverview>("/api/normalization/overview");
  const normalizationParserId = route.startsWith("#normalization/") ? decodeURIComponent(route.slice("#normalization/".length)) : undefined;
  const normalizationDraftRoute = route.startsWith("#normalization-draft/") ? route.slice("#normalization-draft/".length).split("/") : [];
  const normalizationDraftId = normalizationDraftRoute[0] ? decodeURIComponent(normalizationDraftRoute[0]) : undefined;
  const normalizationDraftParserId = normalizationDraftRoute[1] ? decodeURIComponent(normalizationDraftRoute[1]) : undefined;
  const editorParserId = route.startsWith("#editor/") ? decodeURIComponent(route.slice("#editor/".length)) : undefined;
  const draftRoute = route.startsWith("#draft/") ? route.slice("#draft/".length).split("/") : [];
  const editorDraftId = draftRoute[0] ? decodeURIComponent(draftRoute[0]) : undefined;
  const editorDraftParserId = draftRoute[1] ? decodeURIComponent(draftRoute[1]) : undefined;

  useEffect(() => {
    const listener = () => {
      setRoute(window.location.hash);
      setPage(currentPage());
    };
    window.addEventListener("hashchange", listener);
    return () => window.removeEventListener("hashchange", listener);
  }, []);

  function navigate(id: string) {
    window.location.hash = id;
    setRoute(window.location.hash);
    setPage(currentPage());
  }

  function createParserFromRaw(raw: string) {
    setEditorRaw(raw);
    setRawOpen(false);
    navigate("editor");
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark"><Database size={23} /></div>
          <div>
            <div className="brand-title">Parser + Normalizer</div>
            <div className="brand-subtitle">grammar и семантика событий</div>
          </div>
        </div>
        <nav className="navigation" aria-label="Основная навигация">
          {pages.map(({ id, group, label, icon: Icon }, index) => (
            <Fragment key={id}>
              {(index === 0 || pages[index - 1].group !== group) && <div className="nav-section-label">{group}</div>}
              <button
                className={page === id ? "nav-item nav-item-active" : "nav-item"}
                onClick={() => navigate(id)}
                aria-current={page === id ? "page" : undefined}
              >
                <Icon size={18} />
                <span>{label}</span>
              </button>
            </Fragment>
          ))}
        </nav>
        <div className="sidebar-footer">
          <span className="status-dot" />
          <div className="sidebar-release-list"><span>Parser · R{overview.data?.release ?? "…"}</span><span>Normalizer · R{normalizationOverview.data?.release ?? "…"}</span></div>
        </div>
      </aside>
      <main className="main-content">
        <div className="topbar">
          <span className="topbar-title">Рабочая среда автора</span>
          <div className="topbar-actions">
            <select
              className="button button-secondary"
              aria-label="Автообновление данных"
              value={live}
              onChange={(event) => {
                const value = Number(event.target.value) as LiveInterval;
                setLiveInterval(value);
                setLive(value);
              }}
            >
              <option value={0}>Автообновление: выкл</option>
              <option value={15000}>Автообновление: 15 с</option>
              <option value={60000}>Автообновление: 60 с</option>
            </select>
            <button className="button button-secondary" onClick={() => setConnectionOpen(true)}><Database size={16} /> База данных</button>
            <button className="button button-primary" onClick={() => setRawOpen(true)}><Play size={16} /> Проверить строку</button>
          </div>
        </div>
        {overview.loading && <Loading />}
        {overview.error && <ErrorState message={overview.error} retry={overview.reload} />}
        {overview.data && (
          <>
            {page === "overview" && <OverviewPage overview={overview.data} navigate={navigate} />}
            {page === "events" && <EventsPage overview={overview.data} openEvent={setEventLine} />}
            {page === "editor" && <EditorPage key={`${editorParserId ?? "new"}-${editorDraftId ?? ""}-${editorDraftParserId ?? ""}-${editorRaw ?? ""}`} parserId={editorParserId} draftIdentifier={editorDraftId} draftParserId={editorDraftParserId} initialRaw={editorRaw} onPublished={overview.reload} />}
            {page === "parsers" && <ParsersPage openEditor={(parserId) => navigate(parserId ? `editor/${parserId}` : "editor")} openDraft={(draftId, parserId) => navigate(`draft/${encodeURIComponent(draftId)}/${encodeURIComponent(parserId)}`)} />}
            {page === "components" && <ComponentsPage />}
            {page === "releases" && <ReleasesPage />}
            {page === "knowledge" && <KnowledgePage />}
            {page === "quality" && <QualityPage overview={overview.data} />}
            {page === "dream" && <DreamPage onApplied={overview.reload} />}
            {page === "parser-feedback" && <FeedbackPage agent="parser" />}
            {page === "normalization-overview" && normalizationOverview.data && <NormalizationOverviewPage overview={normalizationOverview.data} navigate={navigate} />}
            {page === "normalization-overview" && normalizationOverview.loading && <Loading />}
            {page === "normalization-overview" && normalizationOverview.error && <ErrorState message={normalizationOverview.error} retry={normalizationOverview.reload} />}
            {page === "normalization" && <NormalizationWorkspacePage key={`${normalizationParserId ?? "first"}-${normalizationDraftId ?? ""}`} parserId={normalizationDraftParserId ?? normalizationParserId} draftIdentifier={normalizationDraftId} onChanged={() => { normalizationOverview.reload(); overview.reload(); }} />}
            {page === "normalization-evidence" && <NormalizationEvidencePage />}
            {page === "normalization-registry" && <NormalizationRegistryPage />}
            {page === "normalization-releases" && <NormalizationReleasesPage />}
            {page === "normalization-research" && <NormalizationResearchPage />}
            {page === "normalization-requirements" && <NormalizationRequirementsPage />}
            {page === "normalization-dream" && <NormalizationDreamPage onApplied={() => { normalizationOverview.reload(); overview.reload(); }} />}
            {page === "normalization-feedback" && <FeedbackPage agent="normalization" standalone />}
            {page === "docs" && <DocumentationPage />}
          </>
        )}
      </main>
      {eventLine !== null && <EventDrawer line={eventLine} close={() => setEventLine(null)} />}
      {connectionOpen && <ConnectionDialog close={() => setConnectionOpen(false)} />}
      {rawOpen && <RawDialog close={() => setRawOpen(false)} createParser={createParserFromRaw} />}
    </div>
  );
}
