from pathlib import Path
import re

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from parser_agent.agent import tools as registry_tools
from parser_agent.domain import ParserDefinition
from .registry import RegistryService
from .normalization_service import NormalizationRegistryService


class DraftInput(BaseModel):
    literals: list[dict] = []
    atoms: list[dict] = []
    composites: list[dict] = []
    parsers: list[dict] = []
    family_descriptions: dict[str, str] | None = None


class ExecuteInput(BaseModel):
    raw: str
    parser_id: str | None = None
    component_name: str | None = None


class PreviewInput(DraftInput):
    raw: str
    parser_id: str | None = None
    component_name: str | None = None


class SearchInput(BaseModel):
    query: str
    mode: str = "hybrid"


class RawInput(BaseModel):
    raw: str


class FeedbackResolutionInput(BaseModel):
    resolution: str


class AnalyzeInput(RawInput):
    codec: str | None = None
    path: str = "/message"
    include_advisor: bool = False


class AdvisorInput(BaseModel):
    message: str
    raw: str = ""
    work: dict = {}


class NormalizationDraftInput(BaseModel):
    normalization_fields: list[dict] = []
    lookups: list[dict] = []
    transforms: list[dict] = []
    normalization_components: list[dict] = []
    normalization_profiles: list[dict] = []


class NormalizationPreviewInput(NormalizationDraftInput):
    raw: str
    parser_id: str
    context: dict = {}


class NormalizationSuggestInput(AdvisorInput):
    parser_id: str
    context: dict = {}


ROOT = Path(__file__).resolve().parents[3]
DIST = ROOT / "frontend" / "dist"
DOCS_DIR = ROOT / "docs"
RESEARCH_DIR = ROOT / "tmp"


def documentation_file(root: Path, path: str) -> FileResponse:
    target = (root / path).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Документ не найден")
    return FileResponse(target)


def draft_definitions(payload: DraftInput) -> dict:
    data = payload.model_dump(exclude_none=True)
    data["parsers"] = [
        {key: value for key, value in parser.items() if key in ParserDefinition.model_fields}
        for parser in data["parsers"]
    ]
    return data


def validation_detail(error: ValueError) -> str:
    if not isinstance(error, ValidationError):
        return str(error)
    messages = {
        "too_short": "Нужен хотя бы один элемент",
        "string_pattern_mismatch": "Неверный формат",
        "extra_forbidden": "Неподдерживаемое поле",
    }
    return "\n".join(
        f"{'.'.join(str(part) for part in item['loc'])}: {messages.get(item['type'], item['msg'])}"
        for item in error.errors()
    )


def create_app(service: RegistryService | None = None, normalization_service: NormalizationRegistryService | None = None) -> FastAPI:
    service = service or RegistryService()
    normalization_service = normalization_service or NormalizationRegistryService()
    app = FastAPI(title="Parser Registry UI", version="1.0.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health():
        return {"ok": True, "release": service.snapshot.version}

    @app.get("/api/overview")
    def overview():
        return service.overview()

    @app.get("/api/connections")
    def connections():
        return service.connection_info()

    @app.post("/api/connections")
    def connect(payload: dict):
        database_url = payload.get("database_url", "")
        try:
            result = service.connect(database_url)
            normalization_service.refresh()
            return result
        except ValueError as error:
            raise HTTPException(status_code=400, detail=validation_detail(error)) from error

    @app.post("/api/execute")
    def execute(payload: ExecuteInput):
        return service.execute(payload.raw)

    @app.post("/api/workbench/preview")
    def preview(payload: PreviewInput):
        try:
            return service.preview(payload.model_dump(exclude={"raw", "parser_id", "component_name"}), payload.raw, payload.parser_id, payload.component_name)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=validation_detail(error)) from error

    @app.get("/api/normalization/overview")
    def normalization_overview():
        return normalization_service.overview()

    @app.get("/api/normalization/parsers/{parser_id}")
    def normalization_parser(parser_id: str):
        result = normalization_service.parser_detail(parser_id)
        if not result.get("ok"):
            raise HTTPException(status_code=404, detail="Парсер не найден")
        return result

    @app.post("/api/normalization/preview")
    def normalization_preview(payload: NormalizationPreviewInput):
        if not payload.parser_id:
            raise HTTPException(status_code=400, detail="Укажите parser_id для нормализации")
        definitions = payload.model_dump(exclude={"raw", "parser_id", "context"})
        try:
            return normalization_service.preview(definitions, payload.raw, payload.parser_id, payload.context)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=validation_detail(error)) from error

    @app.post("/api/normalization/suggest")
    def normalization_suggest(payload: NormalizationSuggestInput):
        try:
            return normalization_service.suggest(payload.message, payload.raw, payload.parser_id, payload.work, payload.context)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=validation_detail(error)) from error

    @app.get("/api/normalization/fields")
    def normalization_fields(query: str = "", mode: str = "hybrid"):
        return normalization_service.fields(query, mode)

    @app.get("/api/normalization/components")
    def normalization_components(query: str = "", mode: str = "hybrid"):
        return normalization_service.components(query, mode)

    @app.get("/api/normalization/entities/{kind}")
    def normalization_entities(kind: str, query: str = "", mode: str = "hybrid"):
        return normalization_service.entities(kind, query, mode)

    @app.get("/api/normalization/entities/{kind}/{entity_id}")
    def normalization_entity(kind: str, entity_id: str):
        result = normalization_service.entity(kind, entity_id)
        if not result.get("ok"):
            raise HTTPException(status_code=404, detail="Normalization definition не найдено")
        return result

    @app.get("/api/normalization/evidence")
    def normalization_evidence(parser_id: str = "", limit: int = Query(100, ge=1, le=500)):
        return normalization_service.evidence_list(parser_id, limit)

    @app.get("/api/normalization/evidence/{evidence_id}")
    def normalization_evidence_detail(evidence_id: str):
        result = normalization_service.evidence(evidence_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Normalization Evidence не найдено")
        return result

    @app.post("/api/normalization/evidence/{evidence_id}/normalize")
    def normalization_execute_evidence(evidence_id: str):
        return normalization_service.normalize_evidence(evidence_id)

    @app.get("/api/normalization/research")
    def normalization_research(parser_id: str = "", status: str = "", limit: int = Query(100, ge=1, le=500)):
        return normalization_service.research(parser_id, status, limit)

    @app.get("/api/normalization/research/{research_id}")
    def normalization_research_detail(research_id: int):
        result = normalization_service.research_detail(research_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Normalization Research не найден")
        return result

    @app.get("/api/normalization/feedback")
    def normalization_feedback(status: str | None = "open", category: str = "", query: str = "", target_agent: str = "", own_only: bool = False):
        return normalization_service.feedback(status, category, query, target_agent, own_only)

    @app.post("/api/normalization/feedback/{feedback_id}/resolve")
    def normalization_resolve_feedback(feedback_id: int, payload: FeedbackResolutionInput):
        return normalization_service.resolve_feedback(feedback_id, payload.resolution)

    @app.get("/api/normalization/requirements")
    def normalization_requirements(status: str = "", parser_id: str = ""):
        return normalization_service.requirements(status=status, parser_id=parser_id)

    @app.post("/api/normalization/requirements")
    def normalization_create_requirement(payload: dict):
        return normalization_service.create_requirement(payload)

    @app.get("/api/normalization/requirements/{requirement_id}")
    def normalization_requirement(requirement_id: str):
        result = normalization_service.requirement(requirement_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Extraction requirement не найден")
        return result

    @app.post("/api/normalization/requirements/{requirement_id}/actions")
    def normalization_requirement_action(requirement_id: str, payload: dict):
        return normalization_service.requirement_action(requirement_id, payload.get("action", ""), payload.get("note", ""))

    @app.get("/api/normalization/dream/report")
    def normalization_dream_report():
        return normalization_service.dream_report()

    @app.post("/api/normalization/dream/replay")
    def normalization_dream_replay():
        return normalization_service.dream_replay()

    @app.post("/api/normalization/dream/apply")
    def normalization_dream_apply():
        return normalization_service.dream_apply()

    @app.post("/api/normalization/dream/suggest")
    def normalization_dream_suggest(payload: dict):
        return normalization_service.dream_suggest(payload.get("candidate_id", ""))

    @app.post("/api/normalization/dream/send-to-parser")
    def normalization_dream_send_to_parser(payload: dict):
        return normalization_service.dream_send_to_parser(payload.get("candidate_id", ""))

    @app.get("/api/normalization/drafts")
    def normalization_drafts():
        return normalization_service.drafts()

    @app.post("/api/normalization/drafts")
    def normalization_save_draft(payload: NormalizationDraftInput):
        try:
            return normalization_service.save(payload.model_dump())
        except ValueError as error:
            raise HTTPException(status_code=400, detail=validation_detail(error)) from error

    @app.get("/api/normalization/drafts/{draft_id}")
    def normalization_draft(draft_id: str):
        result = normalization_service.draft(draft_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Normalization draft не найден")
        return result

    @app.get("/api/normalization/drafts/{draft_id}/diff")
    def normalization_draft_diff(draft_id: str):
        return normalization_service.diff(draft_id)

    @app.post("/api/normalization/drafts/{draft_id}/validate")
    def normalization_validate_draft(draft_id: str):
        return normalization_service.validate(draft_id)

    @app.post("/api/normalization/drafts/{draft_id}/publish")
    def normalization_publish_draft(draft_id: str):
        return normalization_service.publish(draft_id)

    @app.get("/api/normalization/releases")
    def normalization_releases():
        return normalization_service.releases()

    @app.get("/api/normalization/releases/{version}")
    def normalization_release(version: int):
        result = normalization_service.release(version)
        if result is None:
            raise HTTPException(status_code=404, detail="Normalization release не найден")
        return result

    @app.get("/api/normalization/releases/{version}/diff")
    def normalization_release_diff(version: int):
        return normalization_service.release_diff(version)

    @app.get("/api/dream/report")
    def dream_report(trigger: str = "manual"):
        if trigger not in {"manual", "normalization", "automatic"}:
            raise HTTPException(status_code=400, detail="invalid dream trigger")
        return service.dream_report(trigger)

    @app.post("/api/dream/replay")
    def dream_replay():
        return service.dream_replay()

    @app.post("/api/dream/apply")
    def dream_apply():
        return service.dream_apply()

    @app.post("/api/workbench/next")
    def next_components(payload: PreviewInput):
        try:
            return service.next_components(payload.model_dump(exclude={"raw", "parser_id", "component_name"}), payload.raw, payload.parser_id, payload.component_name)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=validation_detail(error)) from error

    @app.post("/api/workbench/search")
    def search(payload: SearchInput):
        return service.search_components(payload.query, payload.mode)

    @app.post("/api/workbench/probe")
    def probe(payload: RawInput):
        return service.probe_components(payload.raw)

    @app.post("/api/workbench/analyze")
    def analyze(payload: AnalyzeInput):
        return service.analyze(payload.raw, payload.codec, payload.path, payload.include_advisor)

    @app.post("/api/advisor/chat")
    def advisor_chat(payload: AdvisorInput):
        return service.advisor_chat(payload.message, payload.raw, payload.work)

    @app.get("/api/events")
    def events(
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=100),
        query: str = "",
        parser_id: str = "",
        family: str = "",
        status: str = "",
    ):
        return service.events(offset=offset, limit=limit, query=query, parser_id=parser_id, family=family, status=status)

    @app.get("/api/events/{line}")
    def event(line: int):
        result = service.event(line)
        if result is None:
            raise HTTPException(status_code=404, detail="Пример не найден")
        return result

    @app.get("/api/parsers")
    def parsers():
        return service.parsers()

    @app.get("/api/parsers/{parser_id}")
    def parser_detail(parser_id: str):
        result = service.parser_detail(parser_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Парсер не найден")
        return result

    @app.get("/api/parsers/{parser_id}/contract")
    def parser_contract(parser_id: str):
        result = service.parser_detail(parser_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Парсер не найден")
        return result["output_contract"]

    @app.get("/api/drafts")
    def drafts():
        return service.drafts()

    @app.post("/api/drafts")
    def create_draft(payload: DraftInput):
        try:
            return registry_tools.save_draft.invoke(draft_definitions(payload))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=validation_detail(error)) from error

    @app.put("/api/drafts/{draft_id}")
    def update_draft(draft_id: str, payload: DraftInput):
        try:
            return registry_tools.save_draft.invoke({"draft_id": draft_id, **draft_definitions(payload)})
        except ValueError as error:
            raise HTTPException(status_code=400, detail=validation_detail(error)) from error

    @app.get("/api/drafts/{draft_id}/diff")
    def draft_diff(draft_id: str):
        return service.diff(draft_id)

    @app.post("/api/drafts/{draft_id}/validate")
    def validate_draft(draft_id: str, scope: str = "release"):
        return registry_tools.validate_draft.invoke({"draft_id": draft_id, "scope": scope})

    @app.post("/api/drafts/{draft_id}/execute")
    def execute_draft(draft_id: str, payload: ExecuteInput):
        return registry_tools.execute.invoke({
            "draft_id": draft_id,
            "raw": payload.raw,
            "parser_id": payload.parser_id,
            "component_name": payload.component_name,
        })

    @app.post("/api/drafts/{draft_id}/publish")
    def publish_draft(draft_id: str):
        result = registry_tools.publish_draft.invoke({"draft_id": draft_id})
        if result.get("ok"):
            service.refresh()
            normalization_service.refresh()
        return result

    @app.get("/api/drafts/{draft_id}")
    def get_draft(draft_id: str):
        result = service.draft(draft_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Черновик не найден")
        return result

    @app.get("/api/tree")
    def tree():
        return service.tree()

    @app.get("/api/components")
    def components(kind: str = "", query: str = ""):
        return service.components(kind=kind, query=query)

    @app.get("/api/quality")
    def quality():
        return service.quality()

    @app.get("/api/releases")
    def releases():
        return service.releases()

    @app.get("/api/releases/{version}/diff")
    def release_diff(version: int):
        return service.release_diff(version)

    @app.get("/api/releases/{version}")
    def release(version: int):
        result = service.release(version)
        if result is None:
            raise HTTPException(status_code=404, detail="Release не найден")
        return result

    @app.get("/api/research")
    def research():
        return service.research()

    @app.get("/api/research/{research_id}")
    def research_detail(research_id: int):
        result = service.research_detail(research_id)
        if result is None:
            raise HTTPException(status_code=404, detail="ResearchReport не найден")
        return result

    @app.get("/api/feedback")
    def feedback(agent: str | None = None, target_agent: str = "", status: str | None = None, category: str = "", query: str = "", own_only: bool = False):
        return service.feedback(agent=agent, target_agent=target_agent, status=status, category=category, query=query, own_only=own_only)

    @app.post("/api/feedback/{feedback_id}/resolve")
    def resolve_feedback(feedback_id: int, payload: FeedbackResolutionInput):
        return service.resolve_feedback(feedback_id, payload.resolution)

    @app.get("/api/exports/parser-pack.yaml")
    def export_pack(parser_id: str | None = None, family: str | None = None):
        if (parser_id is None) == (family is None):
            raise HTTPException(status_code=400, detail="Укажите ровно один parser_id или family")
        content = service.export_pack_yaml(parser_id=parser_id, family=family)
        if content is None:
            raise HTTPException(status_code=404, detail="Парсер или семейство не найдено")
        filename = re.sub(r"[^A-Za-z0-9._-]+", "-", parser_id or family or "parser-pack").strip("-")
        return Response(
            content=content,
            media_type="application/yaml; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}.yaml"'},
        )

    @app.get("/docs/{path:path}")
    def docs(path: str):
        return documentation_file(DOCS_DIR, path)

    @app.get("/research/{path:path}")
    def research_file(path: str):
        return documentation_file(RESEARCH_DIR, path)

    if DIST.exists():
        app.mount("/", StaticFiles(directory=DIST, html=True), name="frontend")
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("web.server.main:app", host="127.0.0.1", port=8000, reload=False)
