"""Team registration, verification, and directory endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.models import (
    RegisterTeamRequest,
    RegisterTeamResponse,
    TeamPublicInfo,
    VerifyTeamRequest,
)

router = APIRouter(prefix="/api/teams", tags=["Teams"])


@router.get("", response_model=list[TeamPublicInfo], summary="List registered teams")
async def list_teams(request: Request) -> list[TeamPublicInfo]:
    return request.app.state.manager.list_teams()


@router.post("/register", response_model=RegisterTeamResponse, status_code=201, summary="Register a generic team account")
async def register_team(request: Request, body: RegisterTeamRequest) -> RegisterTeamResponse:
    return await request.app.state.manager.register_team(body.team_name)


@router.post("/verify", response_model=TeamPublicInfo, summary="Verify a team_key credential")
async def verify_team(request: Request, body: VerifyTeamRequest) -> TeamPublicInfo:
    return request.app.state.manager.verify_team_key(body.team_key)


@router.get("/{team_id}/matches", summary="Get team stats and all matches played by this team")
async def get_team_matches(request: Request, team_id: str) -> dict:
    return request.app.state.manager.get_team_profile(team_id)
