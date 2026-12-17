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
    AdvanceKnockoutRequest,
    KnockoutRequest,
    MatchResultLogEntry,
    RegisterTeamRequest,
    RegisterTeamResponse,
    RoundRobinRequest,
    ScoringConfig,
    StandingEntry,
    SwissRequest,
    TeamPublicInfo,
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
    include_deleted: bool = Query(default=True),
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> list[AdminMatchCredential]:
    _check_admin(authorization, x_admin_key)
    return request.app.state.manager.list_admin_credentials(include_deleted=include_deleted)


@router.post("/admin/matches/{match_id}/restore", summary="Restore a soft-deleted match (Admin only)")
async def restore_admin_match(
    request: Request,
    match_id: str,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> dict:
    _check_admin(authorization, x_admin_key)
    return request.app.state.manager.restore_match(match_id)


@router.get("/admin/teams", response_model=list[TeamPublicInfo], summary="List all teams including archived (Admin only)")
async def list_admin_teams(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> list[TeamPublicInfo]:
    _check_admin(authorization, x_admin_key)
    return request.app.state.manager.list_teams(include_deleted=True)


@router.post("/admin/teams", response_model=RegisterTeamResponse, status_code=201, summary="Register a team from Admin (Admin only)")
async def admin_register_team(
    request: Request,
    body: RegisterTeamRequest,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> RegisterTeamResponse:
    _check_admin(authorization, x_admin_key)
    return await request.app.state.manager.register_team(body.team_name)


@router.post("/admin/teams/{team_id}/rotate-key", response_model=RegisterTeamResponse, summary="Regenerate a team's secret team_key (Admin only)")
async def rotate_team_key(
    request: Request,
    team_id: str,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> RegisterTeamResponse:
    _check_admin(authorization, x_admin_key)
    return await request.app.state.manager.rotate_team_key(team_id)


@router.delete("/admin/teams/{team_id}", summary="Soft-delete a team (Admin only)")
async def soft_delete_team(
    request: Request,
    team_id: str,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> dict:
    _check_admin(authorization, x_admin_key)
    return request.app.state.manager.soft_delete_team(team_id)


@router.post("/admin/teams/{team_id}/restore", summary="Restore a soft-deleted team (Admin only)")
async def restore_team(
    request: Request,
    team_id: str,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> dict:
    _check_admin(authorization, x_admin_key)
    return request.app.state.manager.restore_team(team_id)


@router.get("/admin/scoring", response_model=ScoringConfig, summary="Get current pointing scheme")
async def get_scoring_config(request: Request) -> ScoringConfig:
    return request.app.state.manager.scoring


@router.put("/admin/scoring", response_model=ScoringConfig, summary="Update pointing scheme (Admin only)")
async def update_scoring_config(
    request: Request,
    body: ScoringConfig,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> ScoringConfig:
    _check_admin(authorization, x_admin_key)
    return request.app.state.manager.update_scoring(body)


@router.post("/admin/knockout", summary="Generate knockout pairings for selected teams (Admin only)")
async def create_knockout_round(
    request: Request,
    body: KnockoutRequest,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> dict:
    _check_admin(authorization, x_admin_key)
    return await request.app.state.manager.create_knockout_round(body)


@router.post("/admin/knockout/advance", summary="Advance winners from a completed knockout round (Admin only)")
async def advance_knockout_round(
    request: Request,
    body: AdvanceKnockoutRequest,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> dict:
    _check_admin(authorization, x_admin_key)
    return await request.app.state.manager.advance_knockout_round(body)


@router.post("/admin/round-robin", summary="Generate full Round-Robin schedule (Admin only)")
async def create_round_robin(
    request: Request,
    body: RoundRobinRequest,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> dict:
    _check_admin(authorization, x_admin_key)
    return await request.app.state.manager.create_round_robin(body)


@router.post("/admin/swiss", summary="Generate Swiss pairings by current standings (Admin only)")
async def create_swiss_round(
    request: Request,
    body: SwissRequest,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> dict:
    _check_admin(authorization, x_admin_key)
    return await request.app.state.manager.create_swiss_round(body)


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
