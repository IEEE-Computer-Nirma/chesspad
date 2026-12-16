"""FastAPI application entry point for ArenaChess Matchup API & UI."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.engine import EngineError
from app.manager import MatchManager
from app.models import ErrorResponse, MatchStatus
from app.routes.matches import router as matches_router
from app.routes.results import router as results_router
from app.routes.teams import router as teams_router
from app.routes.ws import router as ws_router

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    manager = MatchManager()
    manager.load_from_storage()
    app.state.manager = manager
    yield
    manager.shutdown()


app = FastAPI(
    title=settings.app_title,
    version=settings.app_version,
    description=(
        "FIDE-compliant Chess Matchup API with server-authoritative monotonic clocks, "
        "token-authenticated session management, WebSocket & long-polling support, "
        "and a live spectator/player Web UI."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(EngineError)
async def engine_error_handler(_request: Request, exc: EngineError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=ErrorResponse(code=exc.code, message=exc.message).model_dump(),
    )


app.include_router(matches_router)
app.include_router(results_router)
app.include_router(teams_router)
app.include_router(ws_router)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.mount("/match/static", StaticFiles(directory=str(STATIC_DIR)), name="match_static")


@app.get("/health", tags=["System"])
async def health_check(request: Request) -> dict:
    manager: MatchManager = request.app.state.manager
    active_count = sum(1 for s in manager.sessions.values() if s.status == MatchStatus.ACTIVE)
    return {
        "status": "ok",
        "total_matches": len(manager.sessions),
        "active_matches": active_count,
    }


def _index_file() -> Path:
    root_idx = BASE_DIR / "index.html"
    return root_idx if root_idx.exists() else STATIC_DIR / "index.html"


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    return FileResponse(_index_file())


@app.get("/match/{match_id}", include_in_schema=False)
async def serve_match_page(match_id: str) -> FileResponse:
    return FileResponse(_index_file())


@app.get("/admin", include_in_schema=False)
async def serve_admin_page() -> FileResponse:
    return FileResponse(_index_file())


@app.get("/SKILL.md", response_class=PlainTextResponse, include_in_schema=False)
@app.get("/llms.txt", response_class=PlainTextResponse, include_in_schema=False)
async def serve_agent_skill() -> PlainTextResponse:
    skill_file = BASE_DIR / "SKILL.md"
    if skill_file.exists():
        return PlainTextResponse(skill_file.read_text(encoding="utf-8"), media_type="text/markdown")
    return PlainTextResponse("Skill file not found.", status_code=404)
