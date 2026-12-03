from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import registry_tools
from .registry import RegistryService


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


ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "frontend" / "dist"
DOCS_DIR = ROOT.parent / "docs"
RESEARCH_DIR = ROOT.parent / "research"


def documentation_file(root: Path, path: str) -> FileResponse:
    target = (root / path).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Документ не найден")
    return FileResponse(target)


def create_app(service: RegistryService | None = None) -> FastAPI:
    service = service or RegistryService()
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
            return service.connect(database_url)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/api/execute")
    def execute(payload: ExecuteInput):
        return service.execute(payload.raw)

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

    @app.get("/api/drafts")
    def drafts():
        return service.drafts()

    @app.post("/api/drafts")
    def create_draft(payload: DraftInput):
        return registry_tools.save_draft.invoke(payload.model_dump(exclude_none=True))

    @app.put("/api/drafts/{draft_id}")
    def update_draft(draft_id: str, payload: DraftInput):
        return registry_tools.save_draft.invoke({"draft_id": draft_id, **payload.model_dump(exclude_none=True)})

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
    def feedback():
        return service.feedback()

    @app.get("/docs/{path:path}")
    def docs(path: str):
        return documentation_file(DOCS_DIR, path)

    @app.get("/research/{path:path}")
    def research(path: str):
        return documentation_file(RESEARCH_DIR, path)

    if DIST.exists():
        app.mount("/", StaticFiles(directory=DIST, html=True), name="frontend")
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("webui.server.main:app", host="127.0.0.1", port=8000, reload=False)
