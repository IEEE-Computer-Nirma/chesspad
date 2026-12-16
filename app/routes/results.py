"""Competition results log, CSV export, and standings endpoints."""

from __future__ import annotations

import csv
import io
from typing import Optional

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import PlainTextResponse

from app.config import settings
from app.engine import EngineError
from app.models import (
    AdminMatchCredential,
    AdminSettingsRequest,
    BatchPairingsRequest,
    CreateMatchResponse,
    MatchResultLogEntry,
    RegisterTeamResponse,
    StandingEntry,
)

router = APIRouter(prefix="/api", tags=["Competition"])


def _check_admin(authorization: Optional[str], x_admin_key: Optional[str]) -> None:
    import secrets

    if not settings.admin_api_key:
        return
    provided = x_admin_key.strip() if x_admin_key else None
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not (provided and secrets.compare_digest(provided, settings.admin_api_key)):
        raise EngineError("UNAUTHORIZED", "Invalid admin password.", status_code=401)


@router.post("/admin/verify", summary="Verify organizer admin password")
async def verify_admin_key(
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> dict:
    _check_admin(authorization, x_admin_key)
    return {"authorized": True, "password_configured": bool(settings.admin_api_key)}


@router.get("/admin/matches", response_model=list[AdminMatchCredential], summary="List all matches with passcodes and tokens (Admin only)")
async def list_admin_matches(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> list[AdminMatchCredential]:
    _check_admin(authorization, x_admin_key)
    return request.app.state.manager.list_admin_credentials()


@router.post("/admin/teams/{team_id}/rotate-key", response_model=RegisterTeamResponse, summary="Rotate a team's secret team_key (Admin only)")
async def rotate_team_key(
    request: Request,
    team_id: str,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> RegisterTeamResponse:
    _check_admin(authorization, x_admin_key)
    return await request.app.state.manager.rotate_team_key(team_id)


@router.post("/admin/pairings", response_model=list[CreateMatchResponse], status_code=201, summary="Create round-robin pairings for selected teams (Admin only)")
async def create_round_robin_pairings(
    request: Request,
    body: BatchPairingsRequest,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> list[CreateMatchResponse]:
    _check_admin(authorization, x_admin_key)
    return await request.app.state.manager.create_round_robin_pairings(body)


@router.get("/admin/settings", summary="Get public/admin runtime settings")
async def get_settings(request: Request) -> dict:
    return {"registration_open": request.app.state.manager.registration_open}


@router.post("/admin/settings", summary="Update runtime settings such as registration_open (Admin only)")
async def update_settings(
    request: Request,
    body: AdminSettingsRequest,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> dict:
    _check_admin(authorization, x_admin_key)
    request.app.state.manager.registration_open = body.registration_open
    return {"registration_open": request.app.state.manager.registration_open}


@router.get("/lookup", summary="Resolve a Match ID or memorable passcode")
async def lookup_match_or_passcode(
    request: Request,
    code: str = Query(..., min_length=2, max_length=64),
) -> dict:
    return request.app.state.manager.lookup_code(code)


@router.get("/results", response_model=list[MatchResultLogEntry], summary="List completed matchoff results")
async def get_results_log(
    request: Request,
    round_name: Optional[str] = Query(default=None, alias="round", description="Optional round/matchoff tag filter."),
) -> list[MatchResultLogEntry]:
    manager = request.app.state.manager
    return manager.get_results_log(round_filter=round_name)


@router.get("/results/export", response_class=PlainTextResponse, summary="Download matchoff results as CSV")
async def export_results_csv(
    request: Request,
    round_name: Optional[str] = Query(default=None, alias="round"),
) -> PlainTextResponse:
    manager = request.app.state.manager
    rows = manager.get_results_log(round_filter=round_name)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "match_id",
        "round",
        "white_name",
        "black_name",
        "winner",
        "winner_name",
        "result",
        "termination",
        "ply",
        "created_at_iso",
        "updated_at_iso",
    ])
    for r in rows:
        writer.writerow([
            r.match_id,
            r.round or "",
            r.white_name,
            r.black_name,
            r.winner or "",
            r.winner_name or "",
            r.result,
            r.termination or "",
            r.ply,
            r.created_at_iso,
            r.updated_at_iso,
        ])

    return PlainTextResponse(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="matchoff_results.csv"'},
    )


@router.get("/standings", response_model=list[StandingEntry], summary="Get aggregated competition leaderboard")
async def get_standings(
    request: Request,
    round_name: Optional[str] = Query(default=None, alias="round"),
) -> list[StandingEntry]:
    manager = request.app.state.manager
    return manager.get_standings(round_filter=round_name)
