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


@router.delete("", summary="Clear all matches, logs, and standings")
async def clear_all_matches(
    request: Request,
    confirm: bool = Query(default=False, description="Must be true to clear all match data."),
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> dict:
    if not confirm:
        from app.engine import EngineError
        raise EngineError("CONFIRM_REQUIRED", "Pass ?confirm=true to clear all matches and logs.", status_code=400)
    token = x_admin_key.strip() if x_admin_key else _extract_token(authorization, None)
    manager = request.app.state.manager
    return await manager.clear_all_matches(token)


@router.delete("/{match_id}", summary="Delete a single match from logs and storage")
async def delete_match(
    request: Request,
    match_id: str,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> dict:
    token = x_admin_key.strip() if x_admin_key else _extract_token(authorization, None)
    manager = request.app.state.manager
    return await manager.delete_match(match_id, token)


@router.post("", response_model=CreateMatchResponse, status_code=201, summary="Create a new match session")
async def create_match(
    request: Request,
    body: CreateMatchRequest,
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
) -> CreateMatchResponse:
    from app.config import settings
    from app.engine import EngineError
    import secrets

    if settings.admin_api_key:
        provided = x_admin_key.strip() if x_admin_key else _extract_token(authorization, None)
        if not (provided and secrets.compare_digest(provided, settings.admin_api_key)):
            raise EngineError("UNAUTHORIZED", "Valid ADMIN_API_KEY required to create matches.", status_code=401)
    manager = request.app.state.manager
    return await manager.create_match(body)


@router.post("/{match_id}/join", response_model=JoinMatchResponse, summary="Join an open seat or unlock a seat with passcode/team_key")
async def join_match(
    request: Request,
    match_id: str,
    body: JoinMatchRequest,
    authorization: Optional[str] = Header(default=None),
    x_player_token: Optional[str] = Header(default=None),
) -> JoinMatchResponse:
    bearer = _extract_token(authorization, x_player_token)
    player_token: Optional[str] = None
    if not body.team_key and bearer and bearer.startswith("cp_"):
        body.team_key = bearer
    elif bearer and not bearer.startswith("cp_"):
        player_token = bearer
    manager = request.app.state.manager
    return await manager.join_match(match_id, body, player_token=player_token)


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


@router.post("/{match_id}/undo", response_model=MatchStateResponse, summary="Undo the last move (immediate for single-player/admin, request+approval for multiplayer)")
async def undo_move(
    request: Request,
    match_id: str,
    authorization: Optional[str] = Header(default=None),
    x_player_token: Optional[str] = Header(default=None),
    x_opponent_token: Optional[str] = Header(default=None),
) -> MatchStateResponse:
    token = _extract_token(authorization, x_player_token)
    opponent_token = x_opponent_token.strip() if x_opponent_token else None
    manager = request.app.state.manager
    return await manager.undo_move(match_id, token, opponent_token=opponent_token)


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
