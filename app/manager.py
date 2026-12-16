"""Match session management, concurrency locks, timeout watchdogs, and WebSocket/long-poll notifications."""

from __future__ import annotations

import asyncio
import json
import secrets
from datetime import datetime, timezone
from typing import Any, Literal, Optional

import chess
from fastapi import WebSocket

from app.clock import ChessClock
from app.config import settings
from app.engine import ChessEngine, EngineError
from app.models import (
    AdminMatchCredential,
    ClockStartMode,
    CreateMatchRequest,
    CreateMatchResponse,
    JoinMatchRequest,
    JoinMatchResponse,
    MatchStateResponse,
    MatchResultLogEntry,
    MatchStatus,
    MatchSummaryResponse,
    MoveRecord,
    PlayerSlot,
    SeatType,
    StandingEntry,
    TerminationReason,
)
from app.storage import MatchStorage


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_token(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(18)}"


_WORDS = (
    "tiger", "eagle", "falcon", "knight", "rook", "bishop", "crown", "castle",
    "spark", "comet", "nova", "atlas", "orbit", "prism", "pulse", "zenith",
)


def _new_passcode(side: Literal["white", "black"]) -> str:
    prefix = "w" if side == "white" else "b"
    word = secrets.choice(_WORDS)
    num = secrets.randbelow(90) + 10
    return f"{prefix}-{word}-{num}"


class MatchSession:
    """Thread/async-safe state container for a single chess match."""

    def __init__(
        self,
        *,
        match_id: str,
        engine: ChessEngine,
        clock: ChessClock,
        clock_start_mode: ClockStartMode,
        auto_claim_draw: bool,
        white_name: Optional[str],
        black_name: Optional[str],
        white_type: SeatType = "agent",
        black_type: SeatType = "agent",
        white_joined: bool,
        black_joined: bool,
        white_token: Optional[str],
        black_token: Optional[str],
        white_passcode: Optional[str] = None,
        black_passcode: Optional[str] = None,
        is_public_join: bool = False,
        admin_token: str,
        status: MatchStatus,
        result: Literal["1-0", "0-1", "1/2-1/2", "*"] = "*",
        winner: Optional[Literal["white", "black", "draw"]] = None,
        termination: Optional[TerminationReason] = None,
        draw_offered_by: Optional[Literal["white", "black"]] = None,
        moves: Optional[list[MoveRecord]] = None,
        created_at_iso: Optional[str] = None,
        updated_at_iso: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> None:
        self.match_id = match_id
        self.engine = engine
        self.clock = clock
        self.clock_start_mode = clock_start_mode
        self.auto_claim_draw = auto_claim_draw
        self.white_name = white_name
        self.black_name = black_name
        self.white_type: SeatType = white_type
        self.black_type: SeatType = black_type
        self.white_joined = white_joined
        self.black_joined = black_joined
        self.white_token = white_token
        self.black_token = black_token
        self.white_passcode = white_passcode
        self.black_passcode = black_passcode
        self.is_public_join = is_public_join
        self.admin_token = admin_token
        self.status = status
        self.result: Literal["1-0", "0-1", "1/2-1/2", "*"] = result
        self.winner = winner
        self.termination = termination
        self.draw_offered_by = draw_offered_by
        self.moves: list[MoveRecord] = moves or []
        self.created_at_iso = created_at_iso or utc_now_iso()
        self.updated_at_iso = updated_at_iso or self.created_at_iso
        self.metadata = metadata

        self.lock = asyncio.Lock()
        self.condition = asyncio.Condition()
        self.websockets: set[WebSocket] = set()
        self.timeout_task: Optional[asyncio.Task] = None

    def resolve_side(self, token: Optional[str]) -> Optional[Literal["white", "black"]]:
        if not token:
            return None
        if self.white_token and secrets.compare_digest(token, self.white_token):
            return "white"
        if self.white_passcode and secrets.compare_digest(token, self.white_passcode):
            return "white"
        if self.black_token and secrets.compare_digest(token, self.black_token):
            return "black"
        if self.black_passcode and secrets.compare_digest(token, self.black_passcode):
            return "black"
        return None

    def is_admin(self, token: Optional[str]) -> bool:
        if not token:
            return False
        return secrets.compare_digest(token, self.admin_token)

    def to_state_response(self, include_moves: bool = True) -> MatchStateResponse:
        clock_snap = self.clock.snapshot()
        is_finished = self.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED)
        return MatchStateResponse(
            match_id=self.match_id,
            status=self.status,
            result=self.result,
            winner=self.winner,
            termination=self.termination,
            turn=self.engine.turn,
            ply=self.engine.ply,
            fullmove_number=self.engine.fullmove_number,
            fen=self.engine.board.fen(),
            start_fen=self.engine.start_fen,
            in_check=self.engine.board.is_check(),
            is_checkmate=self.engine.board.is_checkmate(),
            is_stalemate=self.engine.board.is_stalemate(),
            can_claim_draw=self.engine.can_claim_draw() and not is_finished,
            draw_offered_by=self.draw_offered_by,
            clock_start_mode=self.clock_start_mode,
            auto_claim_draw=self.auto_claim_draw,
            white=PlayerSlot(
                name=self.white_name,
                joined=self.white_joined,
                seat_type=self.white_type,
                has_passcode=bool(self.white_passcode),
            ),
            black=PlayerSlot(
                name=self.black_name,
                joined=self.black_joined,
                seat_type=self.black_type,
                has_passcode=bool(self.black_passcode),
            ),
            clock=clock_snap,
            board_ascii=self.engine.board_ascii(),
            legal_moves_uci=[] if is_finished else self.engine.legal_moves_uci(),
            legal_moves_san=[] if is_finished else self.engine.legal_moves_san(),
            last_move=self.moves[-1] if self.moves else None,
            moves=list(self.moves) if include_moves else [],
            created_at_iso=self.created_at_iso,
            updated_at_iso=self.updated_at_iso,
            metadata=self.metadata,
        )

    def _resolve_winner_name(self) -> Optional[str]:
        if self.winner == "white":
            return self.white_name or "White"
        if self.winner == "black":
            return self.black_name or "Black"
        if self.winner == "draw":
            return "Draw"
        return None

    def to_summary_response(self) -> MatchSummaryResponse:
        clock_snap = self.clock.snapshot()
        return MatchSummaryResponse(
            match_id=self.match_id,
            status=self.status,
            result=self.result,
            winner=self.winner,
            winner_name=self._resolve_winner_name(),
            termination=self.termination,
            turn=self.engine.turn,
            ply=self.engine.ply,
            white=PlayerSlot(
                name=self.white_name,
                joined=self.white_joined,
                seat_type=self.white_type,
                has_passcode=bool(self.white_passcode),
            ),
            black=PlayerSlot(
                name=self.black_name,
                joined=self.black_joined,
                seat_type=self.black_type,
                has_passcode=bool(self.black_passcode),
            ),
            untimed=clock_snap.untimed,
            initial_ms=clock_snap.initial_ms,
            increment_ms=clock_snap.increment_ms,
            white_ms=clock_snap.white_ms,
            black_ms=clock_snap.black_ms,
            created_at_iso=self.created_at_iso,
            updated_at_iso=self.updated_at_iso,
            metadata=self.metadata,
        )


class MatchManager:
    """Coordinates all active and historical chess match sessions."""

    def __init__(self, storage: Optional[MatchStorage] = None) -> None:
        self.storage = storage or MatchStorage(settings.db_path)
        self.sessions: dict[str, MatchSession] = {}

    def load_from_storage(self) -> None:
        rows = self.storage.load_all_matches()
        for row in rows:
            try:
                engine = ChessEngine(start_fen=row["start_fen"])
                moves: list[MoveRecord] = []
                for mv in row["moves"]:
                    engine.board.push(chess.Move.from_uci(mv["uci"]))
                    moves.append(
                        MoveRecord(
                            ply=mv["ply"],
                            move_number=mv["move_number"],
                            side=mv["side"],
                            uci=mv["uci"],
                            san=mv["san"],
                            fen_after=mv["fen_after"],
                            elapsed_ms=mv["elapsed_ms"],
                            clock_after_ms=mv["clock_after_ms"],
                            timestamp_iso=mv["timestamp_iso"],
                        )
                    )
                clock = ChessClock(
                    initial_ms=row["initial_ms"],
                    increment_ms=row["increment_ms"],
                    untimed=bool(row["untimed"]),
                )
                clock.white_ms = row["white_ms"]
                clock.black_ms = row["black_ms"]

                session = MatchSession(
                    match_id=row["match_id"],
                    engine=engine,
                    clock=clock,
                    clock_start_mode=ClockStartMode(row["clock_start_mode"]),
                    auto_claim_draw=bool(row["auto_claim_draw"]),
                    white_name=row["white_name"],
                    black_name=row["black_name"],
                    white_type=row.get("white_type") or "agent",
                    black_type=row.get("black_type") or "agent",
                    white_joined=bool(row["white_joined"]),
                    black_joined=bool(row["black_joined"]),
                    white_token=row["white_token"],
                    black_token=row["black_token"],
                    white_passcode=row.get("white_passcode"),
                    black_passcode=row.get("black_passcode"),
                    is_public_join=bool(row.get("is_public_join", 0)),
                    admin_token=row["admin_token"],
                    status=MatchStatus(row["status"]),
                    result=row["result"] or "*",
                    winner=row["winner"],
                    termination=TerminationReason(row["termination"]) if row["termination"] else None,
                    draw_offered_by=row["draw_offered_by"],
                    moves=moves,
                    created_at_iso=row["created_at_iso"],
                    updated_at_iso=row["updated_at_iso"],
                    metadata=json.loads(row["metadata_json"]) if row["metadata_json"] else None,
                )
                self.sessions[session.match_id] = session
            except Exception:
                # Skip corrupted historical rows rather than failing startup
                continue

    def shutdown(self) -> None:
        for session in self.sessions.values():
            if session.timeout_task and not session.timeout_task.done():
                session.timeout_task.cancel()

    async def delete_match(self, match_id: str, token: Optional[str]) -> dict:
        session = self.get_session(match_id)
        if settings.admin_api_key:
            is_server_admin = bool(token and secrets.compare_digest(token, settings.admin_api_key))
            if not (is_server_admin or session.is_admin(token)):
                raise EngineError("UNAUTHORIZED", "Valid admin token or ADMIN_API_KEY required.", status_code=401)
        elif token is not None and not session.is_admin(token):
            raise EngineError("UNAUTHORIZED", "Invalid admin token.", status_code=401)

        async with session.lock:
            self._cancel_timeout(session)
            session.clock.stop()
            for ws in list(session.websockets):
                try:
                    await ws.close(code=1000, reason="Match deleted")
                except Exception:
                    pass
            session.websockets.clear()

        self.sessions.pop(match_id, None)
        self.storage.delete_match(match_id)
        return {"deleted": match_id}

    async def clear_all_matches(self, token: Optional[str]) -> dict:
        if settings.admin_api_key:
            if not (token and secrets.compare_digest(token, settings.admin_api_key)):
                raise EngineError("UNAUTHORIZED", "Valid ADMIN_API_KEY required to clear all matches.", status_code=401)

        count = len(self.sessions)
        for session in list(self.sessions.values()):
            self._cancel_timeout(session)
            session.clock.stop()
            for ws in list(session.websockets):
                try:
                    await ws.close(code=1000, reason="Server data cleared")
                except Exception:
                    pass
            session.websockets.clear()

        self.sessions.clear()
        self.storage.clear_all()
        return {"cleared": count}

    def get_session(self, match_id: str) -> MatchSession:
        session = self.sessions.get(match_id)
        if not session:
            raise EngineError("MATCH_NOT_FOUND", f"Match '{match_id}' not found.", status_code=404)
        return session

    def list_matches(self, status: Optional[MatchStatus] = None, limit: int = 50) -> list[MatchSummaryResponse]:
        items = list(self.sessions.values())
        if status is not None:
            items = [s for s in items if s.status == status]
        items.sort(key=lambda s: s.updated_at_iso, reverse=True)
        return [s.to_summary_response() for s in items[:limit]]

    def get_results_log(self, round_filter: Optional[str] = None) -> list[MatchResultLogEntry]:
        completed = [s for s in self.sessions.values() if s.status == MatchStatus.COMPLETED]
        if round_filter:
            completed = [
                s for s in completed
                if s.metadata and str(s.metadata.get("round", "")).lower() == round_filter.lower()
            ]
        completed.sort(key=lambda s: s.updated_at_iso, reverse=True)
        return [
            MatchResultLogEntry(
                match_id=s.match_id,
                round=str(s.metadata.get("round")) if s.metadata and s.metadata.get("round") else None,
                white_name=s.white_name or "White",
                black_name=s.black_name or "Black",
                winner=s.winner,
                winner_name=s._resolve_winner_name(),
                result=s.result or "*",
                termination=s.termination.value if s.termination else None,
                ply=s.engine.ply,
                created_at_iso=s.created_at_iso,
                updated_at_iso=s.updated_at_iso,
            )
            for s in completed
        ]

    def get_standings(self, round_filter: Optional[str] = None) -> list[StandingEntry]:
        logs = self.get_results_log(round_filter=round_filter)
        stats: dict[str, dict[str, float | int]] = {}

        def _ensure(name: str) -> dict[str, float | int]:
            if name not in stats:
                stats[name] = {"played": 0, "wins": 0, "draws": 0, "losses": 0, "points": 0.0}
            return stats[name]

        for row in logs:
            w = _ensure(row.white_name)
            b = _ensure(row.black_name)
            w["played"] += 1
            b["played"] += 1
            if row.winner == "white":
                w["wins"] += 1
                w["points"] += 1.0
                b["losses"] += 1
            elif row.winner == "black":
                b["wins"] += 1
                b["points"] += 1.0
                w["losses"] += 1
            elif row.winner == "draw":
                w["draws"] += 1
                b["draws"] += 1
                w["points"] += 0.5
                b["points"] += 0.5

        standings = [
            StandingEntry(
                player_name=name,
                played=int(d["played"]),
                wins=int(d["wins"]),
                draws=int(d["draws"]),
                losses=int(d["losses"]),
                points=float(d["points"]),
                win_rate=round((float(d["points"]) / int(d["played"])) * 100.0, 1) if d["played"] else 0.0,
            )
            for name, d in stats.items()
        ]
        standings.sort(key=lambda x: (-x.points, -x.wins, x.losses, x.player_name.lower()))
        return standings

    def _persist(self, session: MatchSession) -> None:
        self.storage.save_match(
            session.to_state_response(include_moves=False),
            admin_token=session.admin_token,
            white_token=session.white_token,
            black_token=session.black_token,
            white_passcode=session.white_passcode,
            black_passcode=session.black_passcode,
            is_public_join=session.is_public_join,
        )

    def list_admin_credentials(self) -> list[AdminMatchCredential]:
        items = sorted(self.sessions.values(), key=lambda s: s.created_at_iso, reverse=True)
        return [
            AdminMatchCredential(
                match_id=s.match_id,
                round=str(s.metadata.get("round")) if s.metadata and s.metadata.get("round") else None,
                status=s.status,
                white_name=s.white_name,
                black_name=s.black_name,
                white_type=s.white_type,
                black_type=s.black_type,
                white_passcode=s.white_passcode,
                black_passcode=s.black_passcode,
                white_token=s.white_token,
                black_token=s.black_token,
                created_at_iso=s.created_at_iso,
            )
            for s in items
        ]

    def lookup_code(self, code: str) -> dict:
        cleaned = code.strip()
        if cleaned in self.sessions:
            return {"type": "match", "match_id": cleaned, "side": None}
        for s in self.sessions.values():
            if s.white_passcode and secrets.compare_digest(cleaned, s.white_passcode):
                return {"type": "passcode", "match_id": s.match_id, "side": "white"}
            if s.black_passcode and secrets.compare_digest(cleaned, s.black_passcode):
                return {"type": "passcode", "match_id": s.match_id, "side": "black"}
        raise EngineError("NOT_FOUND", f"No match or passcode matching '{cleaned}'.", status_code=404)

    async def _notify(self, session: MatchSession, event_type: str, extra: Optional[dict[str, Any]] = None) -> None:
        async with session.condition:
            session.condition.notify_all()

        if not session.websockets:
            return

        payload = {
            "event": event_type,
            "match": session.to_state_response(include_moves=True).model_dump(),
        }
        if extra:
            payload.update(extra)

        dead: list[WebSocket] = []
        for ws in list(session.websockets):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            session.websockets.discard(ws)

    def _cancel_timeout(self, session: MatchSession) -> None:
        if session.timeout_task and not session.timeout_task.done():
            session.timeout_task.cancel()
            session.timeout_task = None

    def _schedule_timeout(self, session: MatchSession) -> None:
        self._cancel_timeout(session)
        if session.status != MatchStatus.ACTIVE:
            return
        rem_sec = session.clock.remaining_active_seconds()
        if rem_sec is None:
            return

        async def _watchdog() -> None:
            try:
                await asyncio.sleep(rem_sec + 0.015)
                async with session.lock:
                    if session.status != MatchStatus.ACTIVE:
                        return
                    flagged_side = session.clock.is_flagged()
                    if flagged_side is None:
                        # Clock might have been rescheduled; re-arm if still running
                        self._schedule_timeout(session)
                        return
                    self._apply_timeout_locked(session, flagged_side)
                await self._notify(session, "game_over", {"reason": session.termination.value if session.termination else "timeout"})
            except asyncio.CancelledError:
                return

        session.timeout_task = asyncio.create_task(_watchdog())

    def _apply_timeout_locked(self, session: MatchSession, flagged_side: Literal["white", "black"]) -> None:
        session.clock.stop()
        if flagged_side == "white":
            session.clock.white_ms = 0
        else:
            session.clock.black_ms = 0

        opponent: Literal["white", "black"] = "black" if flagged_side == "white" else "white"
        if session.engine.has_insufficient_material_for(opponent):
            session.winner = "draw"
            session.result = "1/2-1/2"
            session.termination = TerminationReason.TIMEOUT_INSUFFICIENT_MATERIAL
        else:
            session.winner = opponent
            session.result = "1-0" if opponent == "white" else "0-1"
            session.termination = TerminationReason.TIMEOUT

        session.status = MatchStatus.COMPLETED
        session.draw_offered_by = None
        session.updated_at_iso = utc_now_iso()
        self._cancel_timeout(session)
        self._persist(session)

    def _check_live_flag_locked(self, session: MatchSession) -> bool:
        if session.status != MatchStatus.ACTIVE:
            return False
        flagged = session.clock.is_flagged()
        if flagged is not None:
            self._apply_timeout_locked(session, flagged)
            return True
        return False

    async def create_match(self, req: CreateMatchRequest) -> CreateMatchResponse:
        engine = ChessEngine(start_fen=req.start_fen)
        clock = ChessClock(
            initial_ms=req.initial_ms,
            increment_ms=req.increment_ms,
            untimed=req.untimed,
        )

        match_id = f"m_{secrets.token_hex(4)}"
        while match_id in self.sessions:
            match_id = f"m_{secrets.token_hex(4)}"

        admin_token = _new_token("adm")
        white_joined = req.white_name is not None
        black_joined = req.black_name is not None
        white_type: SeatType = "open" if (not white_joined and not req.white_passcode) else req.white_type
        black_type: SeatType = "open" if (not black_joined and not req.black_passcode) else req.black_type

        white_token = _new_token("wht") if (white_joined or req.white_passcode) else None
        black_token = _new_token("blk") if (black_joined or req.black_passcode) else None
        white_passcode = req.white_passcode or (_new_passcode("white") if (white_joined and not req.is_public_join) else None)
        black_passcode = req.black_passcode or (_new_passcode("black") if (black_joined and not req.is_public_join) else None)

        both_joined = white_joined and black_joined
        status = MatchStatus.ACTIVE if both_joined else MatchStatus.WAITING

        session = MatchSession(
            match_id=match_id,
            engine=engine,
            clock=clock,
            clock_start_mode=req.clock_start_mode,
            auto_claim_draw=req.auto_claim_draw,
            white_name=req.white_name,
            black_name=req.black_name,
            white_type=white_type,
            black_type=black_type,
            white_joined=white_joined,
            black_joined=black_joined,
            white_token=white_token,
            black_token=black_token,
            white_passcode=white_passcode,
            black_passcode=black_passcode,
            is_public_join=req.is_public_join,
            admin_token=admin_token,
            status=status,
            metadata=req.metadata,
        )

        if both_joined and req.clock_start_mode == ClockStartMode.BOTH_JOINED:
            session.clock.start(session.engine.turn)
            self._schedule_timeout(session)

        self.sessions[match_id] = session
        self._persist(session)

        return CreateMatchResponse(
            match=session.to_state_response(include_moves=True),
            admin_token=admin_token,
            white_token=white_token,
            black_token=black_token,
            white_passcode=white_passcode,
            black_passcode=black_passcode,
        )

    async def join_match(self, match_id: str, req: JoinMatchRequest) -> JoinMatchResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED):
                raise EngineError("GAME_OVER", "Cannot join a finished match.", status_code=409)

            chosen_side: Optional[Literal["white", "black"]] = None
            unlocked_by_passcode = False

            if req.passcode:
                if session.white_passcode and secrets.compare_digest(req.passcode, session.white_passcode):
                    chosen_side = "white"
                    unlocked_by_passcode = True
                elif session.black_passcode and secrets.compare_digest(req.passcode, session.black_passcode):
                    chosen_side = "black"
                    unlocked_by_passcode = True
                else:
                    raise EngineError("INVALID_PASSCODE", "Invalid passcode for this match.", status_code=401)
            else:
                if req.side == "white":
                    if session.white_joined:
                        raise EngineError("SEAT_TAKEN", "White seat is already occupied.", status_code=409)
                    if session.white_passcode and not session.is_public_join and session.white_type != "open":
                        raise EngineError("PASSCODE_REQUIRED", "White seat requires a passcode.", status_code=401)
                    chosen_side = "white"
                elif req.side == "black":
                    if session.black_joined:
                        raise EngineError("SEAT_TAKEN", "Black seat is already occupied.", status_code=409)
                    if session.black_passcode and not session.is_public_join and session.black_type != "open":
                        raise EngineError("PASSCODE_REQUIRED", "Black seat requires a passcode.", status_code=401)
                    chosen_side = "black"
                else:
                    open_sides: list[Literal["white", "black"]] = []
                    if not session.white_joined and (session.is_public_join or session.white_type == "open" or not session.white_passcode):
                        open_sides.append("white")
                    if not session.black_joined and (session.is_public_join or session.black_type == "open" or not session.black_passcode):
                        open_sides.append("black")
                    if not open_sides:
                        raise EngineError("PASSCODE_REQUIRED", "No public open seats available; passcode required.", status_code=401)
                    chosen_side = secrets.choice(open_sides)

            if chosen_side == "white":
                token = session.white_token or _new_token("wht")
                session.white_token = token
                if req.player_name and (not session.white_joined or not unlocked_by_passcode):
                    session.white_name = req.player_name
                elif not session.white_name:
                    session.white_name = req.player_name or "White"
                session.white_joined = True
            else:
                token = session.black_token or _new_token("blk")
                session.black_token = token
                if req.player_name and (not session.black_joined or not unlocked_by_passcode):
                    session.black_name = req.player_name
                elif not session.black_name:
                    session.black_name = req.player_name or "Black"
                session.black_joined = True

            if session.white_joined and session.black_joined:
                session.status = MatchStatus.ACTIVE
                if session.clock_start_mode == ClockStartMode.BOTH_JOINED and not session.clock.running:
                    session.clock.start(session.engine.turn)
                    self._schedule_timeout(session)

            session.updated_at_iso = utc_now_iso()
            self._persist(session)

        display_name = session.white_name if chosen_side == "white" else session.black_name
        await self._notify(session, "player_joined", {"side": chosen_side, "player_name": display_name})
        return JoinMatchResponse(
            match=session.to_state_response(include_moves=True),
            side=chosen_side,
            player_token=token,
        )

    async def get_state(self, match_id: str, include_moves: bool = True) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            timed_out = self._check_live_flag_locked(session)
            state = session.to_state_response(include_moves=include_moves)
        if timed_out:
            await self._notify(session, "game_over", {"reason": "timeout"})
        return state

    async def wait_for_update(self, match_id: str, since_ply: int, timeout: float) -> MatchStateResponse:
        session = self.get_session(match_id)
        clamped_timeout = max(0.5, min(timeout, settings.max_long_poll_timeout))

        async with session.lock:
            self._check_live_flag_locked(session)
            if session.engine.ply > since_ply or session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED):
                return session.to_state_response(include_moves=True)

        async with session.condition:
            try:
                await asyncio.wait_for(
                    session.condition.wait_for(
                        lambda: session.engine.ply > since_ply
                        or session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED)
                    ),
                    timeout=clamped_timeout,
                )
            except asyncio.TimeoutError:
                pass

        async with session.lock:
            self._check_live_flag_locked(session)
            return session.to_state_response(include_moves=True)

    async def submit_move(
        self,
        match_id: str,
        token: Optional[str],
        move_str: str,
        expected_ply: Optional[int] = None,
    ) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if self._check_live_flag_locked(session):
                await self._notify(session, "game_over", {"reason": "timeout"})
                raise EngineError("GAME_OVER", "Match has already ended on time.", status_code=409)

            if session.status == MatchStatus.WAITING:
                raise EngineError("MATCH_NOT_STARTED", "Both players must join before moves can be played.", status_code=409)
            if session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED):
                raise EngineError("GAME_OVER", "Match is already finished.", status_code=409)

            actor_side = session.resolve_side(token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token is required to submit a move.", status_code=401)

            if actor_side != session.engine.turn:
                raise EngineError(
                    "NOT_YOUR_TURN",
                    f"It is currently {session.engine.turn}'s turn.",
                    status_code=409,
                )

            if expected_ply is not None and expected_ply != session.engine.ply:
                raise EngineError(
                    "PLY_MISMATCH",
                    f"Expected ply {expected_ply}, but current ply is {session.engine.ply}.",
                    status_code=409,
                )

            # Validate move before committing clock
            session.engine.parse_move(move_str)

            # Commit clock for moving side
            start_if_idle = session.clock_start_mode == ClockStartMode.FIRST_MOVE
            clk_res = session.clock.commit_move(actor_side, start_if_idle=start_if_idle)
            if clk_res.timed_out:
                self._apply_timeout_locked(session, actor_side)
                await self._notify(session, "game_over", {"reason": "timeout"})
                raise EngineError("TIMEOUT", f"{actor_side} ran out of time.", status_code=409)

            outcome = session.engine.push_move(move_str, auto_claim_draw=session.auto_claim_draw)
            now_iso = utc_now_iso()
            move_rec = MoveRecord(
                ply=outcome.ply,
                move_number=outcome.move_number,
                side=outcome.side,
                uci=outcome.uci,
                san=outcome.san,
                fen_after=outcome.fen_after,
                elapsed_ms=clk_res.elapsed_ms,
                clock_after_ms=clk_res.clock_after_ms,
                timestamp_iso=now_iso,
            )
            session.moves.append(move_rec)
            session.draw_offered_by = None
            session.updated_at_iso = now_iso

            if outcome.is_game_over:
                session.status = MatchStatus.COMPLETED
                session.result = outcome.result
                session.winner = outcome.winner
                session.termination = outcome.termination
                session.clock.stop()
                self._cancel_timeout(session)
            else:
                self._schedule_timeout(session)

            self.storage.save_move(session.match_id, move_rec)
            self._persist(session)
            state = session.to_state_response(include_moves=True)
            event_name = "game_over" if outcome.is_game_over else "move_made"

        await self._notify(session, event_name, {"move": move_rec.model_dump()})
        return state

    async def resign(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if self._check_live_flag_locked(session):
                return session.to_state_response(include_moves=True)
            if session.status != MatchStatus.ACTIVE:
                raise EngineError("GAME_OVER", "Can only resign an active match.", status_code=409)

            actor_side = session.resolve_side(token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token is required to resign.", status_code=401)

            winner: Literal["white", "black"] = "black" if actor_side == "white" else "white"
            session.status = MatchStatus.COMPLETED
            session.winner = winner
            session.result = "1-0" if winner == "white" else "0-1"
            session.termination = TerminationReason.RESIGNATION
            session.draw_offered_by = None
            session.clock.stop()
            self._cancel_timeout(session)
            session.updated_at_iso = utc_now_iso()
            self._persist(session)
            state = session.to_state_response(include_moves=True)

        await self._notify(session, "game_over", {"reason": "resignation", "resigned_by": actor_side})
        return state

    async def offer_or_accept_draw(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if self._check_live_flag_locked(session):
                return session.to_state_response(include_moves=True)
            if session.status != MatchStatus.ACTIVE:
                raise EngineError("GAME_OVER", "Can only offer/accept a draw in an active match.", status_code=409)

            actor_side = session.resolve_side(token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token is required.", status_code=401)

            opponent: Literal["white", "black"] = "black" if actor_side == "white" else "white"
            if session.draw_offered_by == opponent:
                session.status = MatchStatus.COMPLETED
                session.winner = "draw"
                session.result = "1/2-1/2"
                session.termination = TerminationReason.AGREEMENT
                session.draw_offered_by = None
                session.clock.stop()
                self._cancel_timeout(session)
                event_name = "game_over"
            else:
                session.draw_offered_by = actor_side
                event_name = "draw_offered"

            session.updated_at_iso = utc_now_iso()
            self._persist(session)
            state = session.to_state_response(include_moves=True)

        await self._notify(session, event_name, {"by": actor_side})
        return state

    async def claim_draw(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if self._check_live_flag_locked(session):
                return session.to_state_response(include_moves=True)
            if session.status != MatchStatus.ACTIVE:
                raise EngineError("GAME_OVER", "Match is not active.", status_code=409)

            actor_side = session.resolve_side(token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token is required.", status_code=401)

            reason = session.engine.claim_draw_reason()
            if reason is None:
                raise EngineError(
                    "DRAW_NOT_AVAILABLE",
                    "Neither threefold repetition nor fifty-move rule applies.",
                    status_code=409,
                )

            session.status = MatchStatus.COMPLETED
            session.winner = "draw"
            session.result = "1/2-1/2"
            session.termination = reason
            session.draw_offered_by = None
            session.clock.stop()
            self._cancel_timeout(session)
            session.updated_at_iso = utc_now_iso()
            self._persist(session)
            state = session.to_state_response(include_moves=True)

        await self._notify(session, "game_over", {"reason": reason.value, "claimed_by": actor_side})
        return state

    async def abort_match(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED):
                raise EngineError("GAME_OVER", "Match is already finished.", status_code=409)
            if not (session.is_admin(token) or session.resolve_side(token) is not None):
                raise EngineError("UNAUTHORIZED", "Admin or player token required to abort.", status_code=401)
            if session.engine.ply >= 2 and not session.is_admin(token):
                raise EngineError("CANNOT_ABORT", "Match has already started; resign instead.", status_code=409)

            session.status = MatchStatus.ABORTED
            session.result = "*"
            session.winner = None
            session.termination = TerminationReason.ABORTED
            session.draw_offered_by = None
            session.clock.stop()
            self._cancel_timeout(session)
            session.updated_at_iso = utc_now_iso()
            self._persist(session)
            state = session.to_state_response(include_moves=True)

        await self._notify(session, "game_over", {"reason": "aborted"})
        return state

    async def export_pgn(self, match_id: str) -> str:
        session = self.get_session(match_id)
        async with session.lock:
            tc = "-" if session.clock.untimed else f"{session.clock.initial_ms // 1000}+{session.clock.increment_ms // 1000}"
            date_str = session.created_at_iso[:10].replace("-", ".")
            return session.engine.export_pgn(
                match_id=session.match_id,
                white_name=session.white_name or "White",
                black_name=session.black_name or "Black",
                result=session.result or "*",
                termination=session.termination,
                time_control=tc,
                date_str=date_str,
                moves=list(session.moves),
            )
