import { Fragment, useEffect, useState } from "react";
import { Activity, BookOpen, Boxes, ClipboardCheck, Database, FileText, GitBranch, History, Layers3, MessageSquareWarning, Moon, Play, ShieldCheck, SquarePen, Tags, Workflow } from "lucide-react";
import OverviewPage from "./pages/OverviewPage";
import EventsPage from "./pages/EventsPage";
import ParsersPage from "./pages/ParsersPage";
import ComponentsPage from "./pages/ComponentsPage";
import FieldsPage from "./pages/FieldsPage";
import NormalizationPage from "./pages/NormalizationPage";
import NormalizationDreamPage from "./pages/NormalizationDreamPage";
import RequirementsPage from "./pages/RequirementsPage";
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
import { useApi } from "./api";
import type { Overview } from "./types";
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
  { id: "normalization", group: "NORMALIZATION REGISTRY", label: "Нормализация", icon: Workflow },
  { id: "fields", group: "NORMALIZATION REGISTRY", label: "Поля", icon: Tags },
  { id: "requirements", group: "NORMALIZATION REGISTRY", label: "Requirements", icon: ClipboardCheck },
  { id: "normalization-dream", group: "NORMALIZATION REGISTRY", label: "Dream", icon: Moon },
  { id: "normalization-feedback", group: "NORMALIZATION REGISTRY", label: "Feedback", icon: MessageSquareWarning },
  { id: "docs", group: "СИСТЕМА", label: "Документация", icon: BookOpen },
];

function currentPage() {
  const hash = window.location.hash.replace("#", "").split("/")[0];
  if (hash === "draft") return "editor";
  return pages.some((page) => page.id === hash) ? hash : "overview";
}

export default function App() {
  const [page, setPage] = useState(currentPage);
  const [route, setRoute] = useState(window.location.hash);
  const [eventLine, setEventLine] = useState<number | null>(null);
  const [connectionOpen, setConnectionOpen] = useState(false);
  const [rawOpen, setRawOpen] = useState(false);
  const [editorRaw, setEditorRaw] = useState<string | undefined>();
  const overview = useApi<Overview>("/api/overview");
  const normalizationOverview = useApi<{ release: number; parser_release: number }>("/api/normalization/overview");
  const editorParserId = route.startsWith("#editor/") ? decodeURIComponent(route.slice("#editor/".length)) : undefined;
  const draftRoute = route.startsWith("#draft/") ? route.slice("#draft/".length).split("/") : [];
  const editorDraftId = draftRoute[0] ? decodeURIComponent(draftRoute[0]) : undefined;
  const editorDraftParserId = draftRoute[1] ? decodeURIComponent(draftRoute[1]) : undefined;
  const normalizationDraftRoute = route.startsWith("#normalization/draft/") ? route.slice("#normalization/draft/".length).split("/") : [];
  const normalizationDraftId = normalizationDraftRoute[0] ? decodeURIComponent(normalizationDraftRoute[0]) : undefined;
  const normalizationDraftParserId = normalizationDraftRoute[1] ? decodeURIComponent(normalizationDraftRoute[1]) : undefined;
  const normalizationParserId = route.startsWith("#normalization/") && !normalizationDraftId
    ? decodeURIComponent(route.slice("#normalization/".length))
    : undefined;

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
            <div className="brand-title">Реестр парсеров</div>
            <div className="brand-subtitle">создание и проверка</div>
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
            {page === "normalization" && <NormalizationPage key={`${normalizationParserId ?? "new"}-${normalizationDraftId ?? ""}-${normalizationDraftParserId ?? ""}`} parserId={normalizationParserId} draftIdentifier={normalizationDraftId} draftParserId={normalizationDraftParserId} onPublished={overview.reload} />}
            {page === "fields" && <FieldsPage />}
            {page === "requirements" && <RequirementsPage />}
            {page === "normalization-dream" && <NormalizationDreamPage />}
            {page === "releases" && <ReleasesPage />}
            {page === "knowledge" && <KnowledgePage />}
            {page === "quality" && <QualityPage overview={overview.data} />}
            {page === "dream" && <DreamPage />}
            {page === "parser-feedback" && <FeedbackPage agent="parser" />}
            {page === "normalization-feedback" && <FeedbackPage agent="normalization" />}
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
