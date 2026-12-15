"""REST endpoints for chess match creation, joining, moves, draws, resignation, and PGN export."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import PlainTextResponse

from app.models import (
    CreateMatchRequest,
    CreateMatchResponse,
    JoinMatchRequest,
    JoinMatchResponse,
    MatchStateResponse,
    MatchStatus,
    MatchSummaryResponse,
    MoveRequest,
)

router = APIRouter(prefix="/api/matches", tags=["Matches"])


def _extract_token(
    authorization: Optional[str] = Header(default=None),
    x_player_token: Optional[str] = Header(default=None),
) -> Optional[str]:
    if x_player_token:
        return x_player_token.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


@router.get("", response_model=list[MatchSummaryResponse], summary="List matches")
async def list_matches(
    request: Request,
    status: Optional[MatchStatus] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[MatchSummaryResponse]:
    manager = request.app.state.manager
    return manager.list_matches(status=status, limit=limit)


@router.post("", response_model=CreateMatchResponse, status_code=201, summary="Create a new match session")
async def create_match(request: Request, body: CreateMatchRequest) -> CreateMatchResponse:
    manager = request.app.state.manager
    return await manager.create_match(body)


@router.post("/{match_id}/join", response_model=JoinMatchResponse, summary="Join an open seat in a match")
async def join_match(request: Request, match_id: str, body: JoinMatchRequest) -> JoinMatchResponse:
    manager = request.app.state.manager
    return await manager.join_match(match_id, body)


@router.get("/{match_id}", response_model=MatchStateResponse, summary="Get current match state")
async def get_match(
    request: Request,
    match_id: str,
    include_moves: bool = Query(default=True),
) -> MatchStateResponse:
    manager = request.app.state.manager
    return await manager.get_state(match_id, include_moves=include_moves)


@router.get("/{match_id}/wait", response_model=MatchStateResponse, summary="Long-poll for next move or game end")
async def wait_for_match_update(
    request: Request,
    match_id: str,
    since_ply: int = Query(..., ge=0, description="Return immediately if match ply > since_ply or game is over."),
    timeout: float = Query(default=25.0, ge=0.5, le=30.0, description="Max seconds to wait."),
) -> MatchStateResponse:
    manager = request.app.state.manager
    return await manager.wait_for_update(match_id, since_ply=since_ply, timeout=timeout)


@router.post("/{match_id}/moves", response_model=MatchStateResponse, summary="Submit a chess move (UCI or SAN)")
async def submit_move(
    request: Request,
    match_id: str,
    body: MoveRequest,
    authorization: Optional[str] = Header(default=None),
    x_player_token: Optional[str] = Header(default=None),
) -> MatchStateResponse:
    token = _extract_token(authorization, x_player_token)
    manager = request.app.state.manager
    return await manager.submit_move(match_id, token, body.move, expected_ply=body.expected_ply)


@router.post("/{match_id}/resign", response_model=MatchStateResponse, summary="Resign the match")
async def resign_match(
    request: Request,
    match_id: str,
    authorization: Optional[str] = Header(default=None),
    x_player_token: Optional[str] = Header(default=None),
) -> MatchStateResponse:
    token = _extract_token(authorization, x_player_token)
    manager = request.app.state.manager
    return await manager.resign(match_id, token)


@router.post("/{match_id}/draw/offer", response_model=MatchStateResponse, summary="Offer a draw or accept an active draw offer")
async def offer_or_accept_draw(
    request: Request,
    match_id: str,
    authorization: Optional[str] = Header(default=None),
    x_player_token: Optional[str] = Header(default=None),
) -> MatchStateResponse:
    token = _extract_token(authorization, x_player_token)
    manager = request.app.state.manager
    return await manager.offer_or_accept_draw(match_id, token)


@router.post("/{match_id}/draw/claim", response_model=MatchStateResponse, summary="Claim a threefold repetition or 50-move draw")
async def claim_draw(
    request: Request,
    match_id: str,
    authorization: Optional[str] = Header(default=None),
    x_player_token: Optional[str] = Header(default=None),
) -> MatchStateResponse:
    token = _extract_token(authorization, x_player_token)
    manager = request.app.state.manager
    return await manager.claim_draw(match_id, token)


@router.post("/{match_id}/abort", response_model=MatchStateResponse, summary="Abort a match")
async def abort_match(
    request: Request,
    match_id: str,
    authorization: Optional[str] = Header(default=None),
    x_player_token: Optional[str] = Header(default=None),
) -> MatchStateResponse:
    token = _extract_token(authorization, x_player_token)
    manager = request.app.state.manager
    return await manager.abort_match(match_id, token)


@router.get("/{match_id}/pgn", response_class=PlainTextResponse, summary="Export match PGN with clock annotations")
async def get_match_pgn(request: Request, match_id: str) -> PlainTextResponse:
    manager = request.app.state.manager
    pgn = await manager.export_pgn(match_id)
    return PlainTextResponse(
        content=pgn,
        media_type="application/x-chess-pgn",
        headers={"Content-Disposition": f'inline; filename="{match_id}.pgn"'},
    )
