"""Competition results log, CSV export, and standings endpoints."""

from __future__ import annotations

import csv
import io
from typing import Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import PlainTextResponse

from app.models import MatchResultLogEntry, StandingEntry

router = APIRouter(prefix="/api", tags=["Competition"])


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
