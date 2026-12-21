"""FastAPI application entry point for ArenaChess Matchup API & UI."""

from __future__ import annotations

from collections import OrderedDict
from contextlib import asynccontextmanager
from math import ceil
from pathlib import Path
from time import monotonic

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
    if settings.competition_security and not settings.admin_api_key:
        raise RuntimeError("ADMIN_API_KEY is required in competition security mode.")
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


class AuthFailureLimiter:
    """Bounded per-client failure limit. ASGI supplies the trusted peer address."""

    def __init__(self, limit=30, window=60, max_clients=10000, clock=monotonic):
        self.limit = limit
        self.window = window
        self.max_clients = max_clients
        self.clock = clock
        self.failures = OrderedDict()

    def retry_after(self, peer):
        now = self.clock()
        timestamps = self.failures.get(peer, [])
        timestamps[:] = [stamp for stamp in timestamps if now - stamp < self.window]
        if not timestamps:
            self.failures.pop(peer, None)
        if len(timestamps) >= self.limit:
            return max(1, ceil(self.window - (now - timestamps[0])))
        return 0

    def record(self, peer):
        self.retry_after(peer)
        timestamps = self.failures.setdefault(peer, [])
        if len(timestamps) < self.limit:
            timestamps.append(self.clock())
        self.failures.move_to_end(peer)
        if len(self.failures) > self.max_clients:
            self.failures.popitem(last=False)


auth_failures = AuthFailureLimiter()


@app.middleware("http")
async def throttle_authentication_failures(request: Request, call_next):
    path = request.url.path
    authorization = request.headers.get("authorization", "")
    bearer = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
    tokens = (bearer, request.headers.get("x-player-token", ""),
              request.headers.get("x-opponent-token", ""))
    team_login = (path == "/api/teams/verify"
                  or (path.startswith("/api/matches/") and path.endswith("/join"))
                  or (path.startswith("/api/") and any(token.strip().startswith("cp_") for token in tokens)))
    admin_login = path == "/api/admin/verify"
    if not (team_login or admin_login):
        return await call_next(request)
    # Established player tokens are independent of the login limit so a shared
    # network's failed team logins do not interrupt already-connected agents.
    peer = request.client.host if request.client else "unknown"
    bucket = (peer, "team" if team_login else "admin")
    retry = auth_failures.retry_after(bucket)
    if retry:
        return JSONResponse(status_code=429, headers={"Retry-After": str(retry)},
                            content={"code": "AUTH_RATE_LIMIT", "message": "Too many failed authentication attempts."})
    response = await call_next(request)
    if response.status_code == 401:
        auth_failures.record(bucket)
    return response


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
