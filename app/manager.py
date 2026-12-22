"""Match session management, concurrency locks, timeout watchdogs, and WebSocket/long-poll notifications."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
from datetime import datetime, timezone
from typing import Any, Literal, Optional, Union

from fastapi import WebSocket

from app.clock import ChessClock
from app.config import settings
from app.engine import ChessEngine, EngineError
from app.hf_sync import HFDatasetSync
from app.models import (
    AdminMatchCredential,
    AdvanceKnockoutRequest,
    CapturePoints,
    ClockStartMode,
    CreateMatchRequest,
    CreateMatchResponse,
    JoinMatchRequest,
    JoinMatchResponse,
    KnockoutRequest,
    MatchStateResponse,
    MatchResultLogEntry,
    MatchStatus,
    MatchSummaryResponse,
    MoveRecord,
    PlayerSlot,
    RegisterTeamResponse,
    RoundRobinRequest,
    ScoringConfig,
    SeatType,
    StandingEntry,
    SwissRequest,
    TeamPublicInfo,
    TerminationReason,
)
from app.storage import MatchStorage


def _hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _slugify_team(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:28] or f"team-{secrets.token_hex(3)}"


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


_BLITZ_TIEBREAK_INITIAL_MS = 60_000
_BLITZ_TIEBREAK_INCREMENT_MS = 0


def _termination_value(termination: Optional[Union[TerminationReason, str]]) -> Optional[str]:
    if termination is None:
        return None
    return termination.value if hasattr(termination, "value") else str(termination)


def _parse_termination(raw: Optional[str]) -> Optional[Union[TerminationReason, str]]:
    if not raw:
        return None
    try:
        return TerminationReason(raw)
    except ValueError:
        return raw


def _blitz_termination(reason: TerminationReason) -> Union[TerminationReason, str]:
    raw = f"blitz_tiebreak_{reason.value}"
    return _parse_termination(raw) or raw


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
        white_team_id: Optional[str] = None,
        black_team_id: Optional[str] = None,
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
        termination: Optional[Union[TerminationReason, str]] = None,
        draw_offered_by: Optional[Literal["white", "black"]] = None,
        moves: Optional[list[MoveRecord]] = None,
        created_at_iso: Optional[str] = None,
        updated_at_iso: Optional[str] = None,
        deleted_at_iso: Optional[str] = None,
        metadata: Optional[dict] = None,
        tiebreak_match_id: Optional[str] = None,
        parent_match_id: Optional[str] = None,
        tiebreak_round: int = 0,
        tiebreak_color_map: Optional[dict[str, Literal["white", "black"]]] = None,
        outcome_ply: Optional[int] = None,
    ) -> None:
        self.match_id = match_id
        self.engine = engine
        self.clock = clock
        self.clock_start_mode = clock_start_mode
        self.auto_claim_draw = auto_claim_draw
        self.white_name = white_name
        self.black_name = black_name
        self.white_team_id = white_team_id
        self.black_team_id = black_team_id
        self.white_type: SeatType = white_type
        self.black_type: SeatType = black_type
        self.white_joined = white_joined
        self.black_joined = black_joined
        self.white_token = white_token
        self.black_token = black_token
        self.white_passcode = None if white_team_id else white_passcode
        self.black_passcode = None if black_team_id else black_passcode
        self.is_public_join = is_public_join
        self.admin_token = admin_token
        self.status = status
        self.result: Literal["1-0", "0-1", "1/2-1/2", "*"] = result
        self.winner = winner
        self.termination = termination
        self.draw_offered_by = draw_offered_by
        self.undo_requested_by: Optional[Literal["white", "black"]] = None
        self.moves: list[MoveRecord] = moves or []
        self.created_at_iso = created_at_iso or utc_now_iso()
        self.updated_at_iso = updated_at_iso or self.created_at_iso
        self.deleted_at_iso = deleted_at_iso
        self.metadata = metadata
        self.tiebreak_match_id = tiebreak_match_id
        self.parent_match_id = parent_match_id
        self.tiebreak_round = tiebreak_round
        self.tiebreak_color_map: Optional[dict[str, Literal["white", "black"]]] = tiebreak_color_map
        self.outcome_ply = outcome_ply

        self.lock = asyncio.Lock()
        self.condition = asyncio.Condition()
        self.websockets: set[WebSocket] = set()
        self.timeout_task: Optional[asyncio.Task] = None

    def resolve_side(
        self,
        token: Optional[str],
        team_id_lookup: Optional[str] = None,
    ) -> Optional[Literal["white", "black"]]:
        if team_id_lookup:
            if self.white_team_id and team_id_lookup == self.white_team_id:
                return "white"
            if self.black_team_id and team_id_lookup == self.black_team_id:
                return "black"
        if not token:
            return None
        if self.white_token and secrets.compare_digest(token, self.white_token):
            return "white"
        if not self.white_team_id and self.white_passcode and secrets.compare_digest(token, self.white_passcode):
            return "white"
        if self.black_token and secrets.compare_digest(token, self.black_token):
            return "black"
        if not self.black_team_id and self.black_passcode and secrets.compare_digest(token, self.black_passcode):
            return "black"
        return None

    def is_admin(self, token: Optional[str]) -> bool:
        if not token:
            return False
        return secrets.compare_digest(token, self.admin_token)

    @property
    def is_tiebreak(self) -> bool:
        return self.parent_match_id is not None

    @property
    def capture_points(self) -> CapturePoints:
        return CapturePoints(
            white=self.engine.white_capture_points,
            black=self.engine.black_capture_points,
        )

    def to_state_response(self, include_moves: bool = True) -> MatchStateResponse:
        clock_snap = self.clock.snapshot()
        is_finished = self.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED)
        board_locked = is_finished or (self.tiebreak_match_id is not None and not self.is_tiebreak)
        effective_ply = self.outcome_ply if (self.outcome_ply is not None and is_finished) else self.engine.ply
        legal_uci, legal_san = ([], []) if board_locked else self.engine.legal_move_notation()
        return MatchStateResponse(
            match_id=self.match_id,
            status=self.status,
            result=self.result,
            winner=self.winner,
            termination=self.termination,
            turn=self.engine.turn,
            ply=effective_ply,
            fullmove_number=self.engine.fullmove_number,
            fen=self.engine.position_fen(),
            start_fen=self.engine.start_fen,
            in_check=self.engine.board.is_check(),
            is_checkmate=self.engine.board.is_checkmate(),
            is_stalemate=self.engine.board.is_stalemate(),
            can_claim_draw=not board_locked and self.engine.can_claim_draw(),
            draw_offered_by=self.draw_offered_by,
            undo_requested_by=self.undo_requested_by,
            clock_start_mode=self.clock_start_mode,
            auto_claim_draw=self.auto_claim_draw,
            white=PlayerSlot(
                team_id=self.white_team_id,
                name=self.white_name,
                joined=self.white_joined,
                seat_type=self.white_type,
                has_passcode=bool(self.white_passcode),
            ),
            black=PlayerSlot(
                team_id=self.black_team_id,
                name=self.black_name,
                joined=self.black_joined,
                seat_type=self.black_type,
                has_passcode=bool(self.black_passcode),
            ),
            clock=clock_snap,
            board_ascii=self.engine.board_ascii(),
            capture_points=self.capture_points,
            legal_moves_uci=legal_uci,
            legal_moves_san=legal_san,
            last_move=self.moves[-1] if self.moves else None,
            moves=list(self.moves) if include_moves else [],
            created_at_iso=self.created_at_iso,
            updated_at_iso=self.updated_at_iso,
            metadata=self.metadata,
            tiebreak_match_id=self.tiebreak_match_id,
            parent_match_id=self.parent_match_id,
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
        is_finished = self.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED)
        effective_ply = self.outcome_ply if (self.outcome_ply is not None and is_finished) else self.engine.ply
        return MatchSummaryResponse(
            match_id=self.match_id,
            status=self.status,
            result=self.result,
            winner=self.winner,
            winner_name=self._resolve_winner_name(),
            termination=self.termination,
            turn=self.engine.turn,
            ply=effective_ply,
            white=PlayerSlot(
                team_id=self.white_team_id,
                name=self.white_name,
                joined=self.white_joined,
                seat_type=self.white_type,
                has_passcode=bool(self.white_passcode),
            ),
            black=PlayerSlot(
                team_id=self.black_team_id,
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
            capture_points=self.capture_points,
            created_at_iso=self.created_at_iso,
            updated_at_iso=self.updated_at_iso,
            metadata=self.metadata,
            tiebreak_match_id=self.tiebreak_match_id,
            parent_match_id=self.parent_match_id,
        )


class MatchManager:
    """Coordinates all active and historical chess match sessions and team registry."""

    def __init__(
        self,
        storage: Optional[MatchStorage] = None,
        hf_sync: Optional[HFDatasetSync] = None,
    ) -> None:
        self.storage = storage or MatchStorage(settings.db_path)
        self.hf_sync = hf_sync or HFDatasetSync()
        self.sessions: dict[str, MatchSession] = {}
        self.teams: dict[str, dict] = {}
        self.teams_by_key_hash: dict[str, str] = {}
        self.historical_results: list[MatchResultLogEntry] = []
        saved_scoring = self.storage.load_setting("scoring")
        self.scoring = ScoringConfig(**saved_scoring) if saved_scoring else ScoringConfig()

    def _index_team(self, row: dict) -> None:
        self.teams[row["team_id"]] = row
        self.teams_by_key_hash[row["team_key_hash"]] = row["team_id"]

    def resolve_team_by_key(self, raw_key: Optional[str]) -> Optional[dict]:
        if not raw_key:
            return None
        key = raw_key.strip()
        if settings.competition_security and not re.fullmatch(r"cp_[a-z0-9_]+_[a-f0-9]{32}", key):
            return None
        tid = self.teams_by_key_hash.get(_hash_key(key))
        team = self.teams.get(tid) if tid else None
        if team and team.get("deleted_at_iso"):
            return None
        return team

    async def register_team(self, team_name: str) -> RegisterTeamResponse:
        lower = team_name.lower()
        for t in self.teams.values():
            if t["team_name"].lower() == lower:
                raise EngineError("TEAM_EXISTS", f"Team name '{team_name}' is already registered.", status_code=409)

        base_slug = _slugify_team(team_name)
        team_id = base_slug
        suffix = 2
        while team_id in self.teams:
            team_id = f"{base_slug}-{suffix}"
            suffix += 1

        team_key = f"cp_{team_id.replace('-', '_')}_{secrets.token_hex(16)}"
        key_hash = _hash_key(team_key)
        created_at = utc_now_iso()

        row = {
            "team_id": team_id,
            "team_name": team_name,
            "team_name_lower": lower,
            "team_key_hash": key_hash,
            "created_at_iso": created_at,
        }
        self._index_team(row)
        self.storage.save_team(team_id, team_name, key_hash, created_at)

        if self.hf_sync.enabled:
            asyncio.create_task(self.hf_sync.upload_teams(list(self.teams.values())))

        return RegisterTeamResponse(
            team_id=team_id,
            team_name=team_name,
            team_key=team_key,
            created_at_iso=created_at,
        )

    def verify_team_key(self, team_key: str) -> TeamPublicInfo:
        team = self.resolve_team_by_key(team_key)
        if not team:
            raise EngineError("INVALID_TEAM_KEY", "Invalid team_key.", status_code=401)
        return TeamPublicInfo(
            team_id=team["team_id"],
            team_name=team["team_name"],
            created_at_iso=team["created_at_iso"],
        )

    def list_teams(self, include_deleted: bool = False) -> list[TeamPublicInfo]:
        return [
            TeamPublicInfo(
                team_id=t["team_id"],
                team_name=t["team_name"],
                created_at_iso=t["created_at_iso"],
                is_deleted=bool(t.get("deleted_at_iso")),
            )
            for t in self.teams.values()
            if include_deleted or not t.get("deleted_at_iso")
        ]

    async def rotate_team_key(self, team_id: str) -> RegisterTeamResponse:
        team = self.teams.get(team_id)
        if not team:
            raise EngineError("TEAM_NOT_FOUND", f"Team '{team_id}' not found.", status_code=404)
        old_hash = team["team_key_hash"]
        self.teams_by_key_hash.pop(old_hash, None)

        new_key = f"cp_{team_id.replace('-', '_')}_{secrets.token_hex(16)}"
        new_hash = _hash_key(new_key)
        team["team_key_hash"] = new_hash
        self.teams_by_key_hash[new_hash] = team_id
        self.storage.save_team(team_id, team["team_name"], new_hash, team["created_at_iso"])
        if self.hf_sync.enabled:
            asyncio.create_task(self.hf_sync.upload_teams(list(self.teams.values())))
        return RegisterTeamResponse(
            team_id=team_id,
            team_name=team["team_name"],
            team_key=new_key,
            created_at_iso=team["created_at_iso"],
        )

    def soft_delete_team(self, team_id: str) -> dict:
        team = self.teams.get(team_id)
        if not team:
            raise EngineError("TEAM_NOT_FOUND", f"Team '{team_id}' not found.", status_code=404)
        now = utc_now_iso()
        team["deleted_at_iso"] = now
        self.storage.soft_delete_team(team_id, now)
        return {"deleted": team_id, "soft": True}

    def restore_team(self, team_id: str) -> dict:
        team = self.teams.get(team_id)
        if not team:
            raise EngineError("TEAM_NOT_FOUND", f"Team '{team_id}' not found.", status_code=404)
        team["deleted_at_iso"] = None
        self.storage.restore_team(team_id)
        return {"restored": team_id}

    def update_scoring(self, cfg: ScoringConfig) -> ScoringConfig:
        self.scoring = cfg
        self.storage.save_setting("scoring", cfg.model_dump())
        return self.scoring

    def load_from_storage(self) -> None:
        for t in self.storage.load_all_teams():
            self._index_team(t)

        if not self.teams and self.hf_sync.repo_id:
            restored_teams = self.hf_sync.download_json_sync("teams.json")
            if isinstance(restored_teams, list):
                for t in restored_teams:
                    if "team_id" in t and "team_name" in t and "team_key_hash" in t:
                        self._index_team(t)
                        self.storage.save_team(
                            t["team_id"],
                            t["team_name"],
                            t["team_key_hash"],
                            t.get("created_at_iso", utc_now_iso()),
                        )

        rows = self.storage.load_all_matches()
        if not rows and self.hf_sync.repo_id:
            restored_results = self.hf_sync.download_json_sync("results.jsonl")
            if isinstance(restored_results, list):
                for r in restored_results:
                    try:
                        self.historical_results.append(MatchResultLogEntry(**r))
                    except Exception:
                        continue
        restored_sessions: list[MatchSession] = []
        for row in rows:
            try:
                engine = ChessEngine(start_fen=row["start_fen"])
                moves: list[MoveRecord] = []
                seen_plies: set[int] = set()
                for mv in row["moves"]:
                    if mv["ply"] in seen_plies:
                        continue
                    seen_plies.add(mv["ply"])
                    engine.replay_uci_move(mv["uci"])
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

                tiebreak_raw = row.get("tiebreak_json")
                tiebreak_data = json.loads(tiebreak_raw) if tiebreak_raw else {}
                loaded_status = MatchStatus(row["status"])
                outcome_ply = tiebreak_data.get("outcome_ply")
                if outcome_ply is None and loaded_status == MatchStatus.COMPLETED:
                    outcome_ply = row["ply"]

                session = MatchSession(
                    match_id=row["match_id"],
                    engine=engine,
                    clock=clock,
                    clock_start_mode=ClockStartMode(row["clock_start_mode"]),
                    auto_claim_draw=bool(row["auto_claim_draw"]),
                    white_name=row["white_name"],
                    black_name=row["black_name"],
                    white_team_id=row.get("white_team_id"),
                    black_team_id=row.get("black_team_id"),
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
                    status=loaded_status,
                    result=row["result"] or "*",
                    winner=row["winner"],
                    termination=_parse_termination(row["termination"]),
                    draw_offered_by=row["draw_offered_by"],
                    moves=moves,
                    created_at_iso=row["created_at_iso"],
                    updated_at_iso=row["updated_at_iso"],
                    deleted_at_iso=row.get("deleted_at_iso"),
                    metadata=json.loads(row["metadata_json"]) if row["metadata_json"] else None,
                    tiebreak_match_id=tiebreak_data.get("tiebreak_match_id"),
                    parent_match_id=tiebreak_data.get("parent_match_id"),
                    tiebreak_round=int(tiebreak_data.get("tiebreak_round") or 0),
                    tiebreak_color_map=tiebreak_data.get("tiebreak_color_map"),
                    outcome_ply=outcome_ply,
                )
                previous = self.sessions.get(session.match_id)
                if previous is not None:
                    self._cancel_timeout(previous)
                self.sessions[session.match_id] = session
                restored_sessions.append(session)
            except Exception:
                # Skip corrupted historical rows rather than failing startup
                continue

        # A restart may interrupt the two durable writes of a linked abort.
        # Reconcile the currently linked pair before restarting any clocks.
        for session in restored_sessions:
            if session.is_tiebreak or not session.tiebreak_match_id:
                continue
            child = self.sessions.get(session.tiebreak_match_id)
            if child is None:
                continue
            if child.status == MatchStatus.ABORTED and session.status == MatchStatus.ACTIVE:
                self._abort_session(session, child.updated_at_iso)
            elif session.status == MatchStatus.ABORTED and child.status in (MatchStatus.WAITING, MatchStatus.ACTIVE):
                self._abort_session(child, session.updated_at_iso)

        # Restore clocks after all sessions are loaded, including any linked blitz
        # games. Monotonic timestamps are process-local, so restart from the
        # persisted remaining balances and the reconstructed board's turn.
        for session in restored_sessions:
            self._resume_restored_clock(session)

    def _resume_restored_clock(self, session: MatchSession) -> None:
        if (
            session.status == MatchStatus.ACTIVE
            and not session.deleted_at_iso
            and not session.clock.untimed
            and not (session.tiebreak_match_id and not session.is_tiebreak)
            and (session.clock_start_mode == ClockStartMode.BOTH_JOINED or session.moves)
        ):
            session.clock.start(session.engine.turn)
            self._schedule_timeout(session)

    def shutdown(self) -> None:
        for session in self.sessions.values():
            self._cancel_timeout(session)
            if session.clock.running:
                # Checkpoint elapsed time through shutdown. During downtime the
                # saved balances stay frozen and restart resumes the active side.
                session.clock.stop()
                self._persist(session)

    def _active_linked_match(self, session: MatchSession) -> Optional[MatchSession]:
        if session.status not in (MatchStatus.ACTIVE, MatchStatus.WAITING):
            return None
        linked = self.sessions.get(session.parent_match_id if session.is_tiebreak else session.tiebreak_match_id)
        if linked is None or linked.status not in (MatchStatus.ACTIVE, MatchStatus.WAITING):
            return None
        if session.is_tiebreak and linked.tiebreak_match_id != session.match_id:
            return None
        return linked

    async def delete_match(self, match_id: str, token: Optional[str]) -> dict:
        session = self.get_session(match_id)
        if settings.admin_api_key:
            is_server_admin = bool(token and secrets.compare_digest(token, settings.admin_api_key))
            if not (is_server_admin or session.is_admin(token)):
                raise EngineError("UNAUTHORIZED", "Valid admin token or ADMIN_API_KEY required.", status_code=401)
        elif token is not None and not session.is_admin(token):
            raise EngineError("UNAUTHORIZED", "Invalid admin token.", status_code=401)

        async with session.lock:
            now = utc_now_iso()
            linked = self._active_linked_match(session)
            sessions = [session] + ([linked] if linked and not linked.deleted_at_iso else [])
            for item in sessions:
                self._cancel_timeout(item)
                item.clock.stop()
                self._persist(item)
                item.deleted_at_iso = now
                self.storage.soft_delete_match(item.match_id, now)

            for item in sessions:
                for ws in list(item.websockets):
                    try:
                        await ws.close(code=1000, reason="Match archived")
                    except Exception:
                        pass
                item.websockets.clear()

        return {"deleted": match_id, "soft": True}

    def restore_match(self, match_id: str) -> dict:
        session = self.get_session(match_id)
        if session.deleted_at_iso:
            linked = self._active_linked_match(session)
            sessions = [session]
            if linked and linked.deleted_at_iso == session.deleted_at_iso:
                sessions.append(linked)
            for item in sessions:
                item.deleted_at_iso = None
                self.storage.restore_match(item.match_id)
                self._resume_restored_clock(item)
        return {"restored": match_id}

    async def clear_all_matches(self, token: Optional[str]) -> dict:
        if settings.admin_api_key:
            if not (token and secrets.compare_digest(token, settings.admin_api_key)):
                raise EngineError("UNAUTHORIZED", "Valid ADMIN_API_KEY required to clear all matches.", status_code=401)

        now = utc_now_iso()
        count = 0
        for session in list(self.sessions.values()):
            if session.deleted_at_iso:
                continue
            count += 1
            self._cancel_timeout(session)
            session.clock.stop()
            self._persist(session)
            session.deleted_at_iso = now
            for ws in list(session.websockets):
                try:
                    await ws.close(code=1000, reason="Matches archived")
                except Exception:
                    pass
            session.websockets.clear()

        self.historical_results.clear()
        self.storage.soft_delete_all_matches(now)
        return {"cleared": count, "soft": True}

    def get_session(self, match_id: str) -> MatchSession:
        session = self.sessions.get(match_id)
        if not session:
            raise EngineError("MATCH_NOT_FOUND", f"Match '{match_id}' not found.", status_code=404)
        return session

    def get_team_profile(self, team_id: str) -> dict:
        team = self.teams.get(team_id)
        if not team:
            raise EngineError("TEAM_NOT_FOUND", f"Team '{team_id}' not found.", status_code=404)

        team_name = team["team_name"]
        # Collect active/waiting matches + completed results for this team
        active_matches = [
            s.to_summary_response().model_dump()
            for s in self.sessions.values()
            if not s.deleted_at_iso
            and s.status in (MatchStatus.ACTIVE, MatchStatus.WAITING)
            and (s.white_team_id == team_id or s.black_team_id == team_id)
        ]
        completed_matches = [
            r.model_dump()
            for r in self.get_results_log()
            if (r.white_team_id == team_id or r.black_team_id == team_id)
            or (not r.white_team_id and r.white_name.lower() == team_name.lower())
            or (not r.black_team_id and r.black_name.lower() == team_name.lower())
        ]

        wins = draws = losses = 0
        points = 0.0
        for r in completed_matches:
            if r.get("white_team_id") == team_id:
                is_white = True
            elif r.get("black_team_id") == team_id:
                is_white = False
            else:
                is_white = r.get("white_name", "").lower() == team_name.lower()
            w = r.get("winner")
            if w == "draw":
                draws += 1
                points += self.scoring.draw_points
            elif (w == "white" and is_white) or (w == "black" and not is_white):
                wins += 1
                points += self.scoring.win_points
            elif w in ("white", "black"):
                losses += 1
                points += self.scoring.loss_points
        played = wins + draws + losses
        return {
            "team": TeamPublicInfo(
                team_id=team["team_id"],
                team_name=team_name,
                created_at_iso=team["created_at_iso"],
            ).model_dump(),
            "stats": {
                "played": played,
                "wins": wins,
                "draws": draws,
                "losses": losses,
                "points": points,
                "win_rate": round(((wins + 0.5 * draws) / played) * 100.0, 1) if played else 0.0,
            },
            "active_matches": active_matches,
            "completed_matches": completed_matches,
        }

    def list_matches(self, status: Optional[MatchStatus] = None, limit: int = 50) -> list[MatchSummaryResponse]:
        items = [s for s in self.sessions.values() if not s.deleted_at_iso]
        if status is not None:
            items = [s for s in items if s.status == status]
        items.sort(key=lambda s: s.updated_at_iso, reverse=True)
        return [s.to_summary_response() for s in items[:limit]]

    def get_results_log(self, round_filter: Optional[str] = None) -> list[MatchResultLogEntry]:
        completed = [
            s
            for s in self.sessions.values()
            if not s.deleted_at_iso
            and not s.is_tiebreak
            and s.status == MatchStatus.COMPLETED
            and s.winner in ("white", "black")
        ]
        entries = [
            MatchResultLogEntry(
                match_id=s.match_id,
                round=str(s.metadata.get("round")) if s.metadata and s.metadata.get("round") else None,
                white_team_id=s.white_team_id,
                black_team_id=s.black_team_id,
                white_name=s.white_name or "White",
                black_name=s.black_name or "Black",
                winner=s.winner,
                winner_name=s._resolve_winner_name(),
                result=s.result or "*",
                termination=_termination_value(s.termination),
                ply=s.outcome_ply if s.outcome_ply is not None else s.engine.ply,
                created_at_iso=s.created_at_iso,
                updated_at_iso=s.updated_at_iso,
            )
            for s in completed
        ]
        known_ids = set(self.sessions.keys())
        for hist in self.historical_results:
            if hist.match_id not in known_ids:
                entries.append(hist)
        if round_filter:
            entries = [e for e in entries if e.round and e.round.lower() == round_filter.lower()]
        entries.sort(key=lambda e: e.updated_at_iso, reverse=True)
        return entries

    def get_standings(self, round_filter: Optional[str] = None) -> list[StandingEntry]:
        logs = self.get_results_log(round_filter=round_filter)
        stats: dict[str, dict[str, float | int | str]] = {}

        def _identity(team_id: Optional[str], raw_name: str) -> tuple[str, str]:
            if team_id and team_id in self.teams:
                return f"team:{team_id}", self.teams[team_id]["team_name"]
            cleaned = (raw_name or "").strip() or "Unknown"
            return f"name:{cleaned.lower()}", cleaned

        def _ensure(key: str, display_name: str) -> dict[str, float | int | str]:
            if key not in stats:
                stats[key] = {
                    "display_name": display_name,
                    "played": 0,
                    "wins": 0,
                    "draws": 0,
                    "losses": 0,
                    "points": 0.0,
                }
            return stats[key]

        for row in logs:
            w_key, w_name = _identity(row.white_team_id, row.white_name)
            b_key, b_name = _identity(row.black_team_id, row.black_name)
            w = _ensure(w_key, w_name)
            b = _ensure(b_key, b_name)
            w["played"] = int(w["played"]) + 1
            b["played"] = int(b["played"]) + 1
            if row.winner == "white":
                w["wins"] = int(w["wins"]) + 1
                w["points"] = float(w["points"]) + self.scoring.win_points
                b["losses"] = int(b["losses"]) + 1
                b["points"] = float(b["points"]) + self.scoring.loss_points
            elif row.winner == "black":
                b["wins"] = int(b["wins"]) + 1
                b["points"] = float(b["points"]) + self.scoring.win_points
                w["losses"] = int(w["losses"]) + 1
                w["points"] = float(w["points"]) + self.scoring.loss_points
            elif row.winner == "draw":
                w["draws"] = int(w["draws"]) + 1
                b["draws"] = int(b["draws"]) + 1
                w["points"] = float(w["points"]) + self.scoring.draw_points
                b["points"] = float(b["points"]) + self.scoring.draw_points

        standings = []
        for d in stats.values():
            played = int(d["played"])
            wins = int(d["wins"])
            draws = int(d["draws"])
            losses = int(d["losses"])
            points = round(float(d["points"]), 2)
            win_rate = round(((wins + 0.5 * draws) / played) * 100.0, 1) if played else 0.0
            standings.append(
                StandingEntry(
                    player_name=str(d["display_name"]),
                    played=played,
                    wins=wins,
                    draws=draws,
                    losses=losses,
                    points=points,
                    win_rate=win_rate,
                )
            )
        standings.sort(key=lambda x: (-x.points, -x.wins, x.losses, x.player_name.lower()))
        return standings

    def _persist(self, session: MatchSession, *, move: Optional[MoveRecord] = None,
                 state: Optional[MatchStateResponse] = None) -> None:
        tiebreak_info = None
        if (
            session.tiebreak_match_id is not None
            or session.parent_match_id is not None
            or session.tiebreak_round
            or session.tiebreak_color_map is not None
            or session.outcome_ply is not None
        ):
            tiebreak_info = {
                "tiebreak_match_id": session.tiebreak_match_id,
                "parent_match_id": session.parent_match_id,
                "tiebreak_round": session.tiebreak_round,
                "tiebreak_color_map": session.tiebreak_color_map,
                "outcome_ply": session.outcome_ply,
            }
        self.storage.save_match(
            state if state is not None else session.to_state_response(include_moves=False),
            admin_token=session.admin_token,
            white_token=session.white_token,
            black_token=session.black_token,
            white_passcode=session.white_passcode,
            black_passcode=session.black_passcode,
            is_public_join=session.is_public_join,
            tiebreak_info=tiebreak_info,
            move=move,
        )

    def list_admin_credentials(self, include_deleted: bool = True) -> list[AdminMatchCredential]:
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
                is_deleted=bool(s.deleted_at_iso),
            )
            for s in items
            if include_deleted or not s.deleted_at_iso
        ]

    def _active_team_ids(self, team_ids: list[str]) -> list[str]:
        valid_ids = [tid for tid in team_ids if tid in self.teams and not self.teams[tid].get("deleted_at_iso")]
        if len(valid_ids) < 2:
            raise EngineError("NOT_ENOUGH_TEAMS", "At least 2 active registered teams are required.", status_code=400)
        return valid_ids

    def _round_sessions(self, round_name: str) -> list[MatchSession]:
        sessions = [
            session for session in self.sessions.values()
            if not session.is_tiebreak
            and not session.deleted_at_iso
            and (session.metadata or {}).get("round") == round_name
        ]
        return sorted(sessions, key=lambda session: (session.created_at_iso, session.match_id))

    def _ensure_new_round(self, round_name: str) -> None:
        if self._round_sessions(round_name):
            raise EngineError("ROUND_EXISTS", f"Round '{round_name}' already exists.", status_code=409)

    async def create_knockout_round(self, req: KnockoutRequest) -> dict:
        self._ensure_new_round(req.round_name)
        ordered = self._active_team_ids(req.team_ids)
        if len(set(ordered)) != len(ordered):
            raise EngineError("DUPLICATE_TEAMS", "Each team may appear only once in a knockout round.", status_code=400)
        if req.shuffle:
            secrets.SystemRandom().shuffle(ordered)

        bye_team_id = ordered.pop() if len(ordered) % 2 == 1 else None
        metadata = {"round": req.round_name, "format": "knockout", "bye_team_id": bye_team_id}
        created = []
        for i in range(0, len(ordered), 2):
            res = await self.create_match(
                CreateMatchRequest(
                    white_team_id=ordered[i],
                    black_team_id=ordered[i + 1],
                    initial_ms=req.initial_ms,
                    increment_ms=req.increment_ms,
                    untimed=req.untimed,
                    clock_start_mode=req.clock_start_mode,
                    metadata=metadata,
                )
            )
            created.append(res.match.match_id)

        return {
            "round_name": req.round_name,
            "matches_created": created,
            "bye_team_id": bye_team_id,
        }

    async def advance_knockout_round(self, req: AdvanceKnockoutRequest) -> dict:
        round_sessions = self._round_sessions(req.from_round)
        if not round_sessions:
            raise EngineError("NOT_FOUND", f"No matches found for round '{req.from_round}'.", status_code=404)

        unfinished = [s.match_id for s in round_sessions if s.status not in (MatchStatus.COMPLETED, MatchStatus.ABORTED)]
        if unfinished:
            raise EngineError(
                "ROUND_INCOMPLETE",
                f"Round '{req.from_round}' still has unfinished matches: {', '.join(unfinished)}.",
                status_code=409,
            )

        self._ensure_new_round(req.to_round)
        previous_byes = {
            s.metadata["bye_team_id"] for s in round_sessions
            if s.metadata and s.metadata.get("format") == "knockout"
            and isinstance(s.metadata.get("bye_team_id"), str)
        }
        if len(previous_byes) > 1:
            raise EngineError("ROUND_CONFLICT", "Round contains conflicting bye records.", status_code=409)
        # Store the bye with every main match in its round. It survives a restart
        # and enters the next round exactly once, without creating a fake result.
        # Put it first so it plays if this round also needs a bye.
        winners: list[str] = list(previous_byes)
        for s in round_sessions:
            if s.status != MatchStatus.COMPLETED:
                continue
            if s.winner == "white" and s.white_team_id:
                winners.append(s.white_team_id)
            elif s.winner == "black" and s.black_team_id:
                winners.append(s.black_team_id)
        if len(set(winners)) != len(winners):
            raise EngineError("ROUND_CONFLICT", "Round contains a team advancing more than once.", status_code=409)

        active_winners = self._active_team_ids(winners)
        bye_team_id = active_winners.pop() if len(active_winners) % 2 == 1 else None
        metadata = {"round": req.to_round, "format": "knockout", "from_round": req.from_round,
                    "bye_team_id": bye_team_id}
        created = []
        for i in range(0, len(active_winners), 2):
            res = await self.create_match(
                CreateMatchRequest(
                    white_team_id=active_winners[i],
                    black_team_id=active_winners[i + 1],
                    initial_ms=req.initial_ms,
                    increment_ms=req.increment_ms,
                    untimed=req.untimed,
                    clock_start_mode=req.clock_start_mode,
                    metadata=metadata,
                )
            )
            created.append(res.match.match_id)

        return {
            "round_name": req.to_round,
            "matches_created": created,
            "bye_team_id": bye_team_id,
        }

    async def create_round_robin(self, req: RoundRobinRequest) -> dict:
        rotation: list[Optional[str]] = list(self._active_team_ids(req.team_ids))
        if len(rotation) % 2 == 1:
            rotation.append(None)

        n = len(rotation)
        created = []
        for round_idx in range(n - 1):
            round_label = f"{req.round_prefix} R{round_idx + 1}"
            for i in range(n // 2):
                t1 = rotation[i]
                t2 = rotation[n - 1 - i]
                if t1 is None or t2 is None:
                    continue
                white_id, black_id = (t1, t2) if (round_idx + i) % 2 == 0 else (t2, t1)
                res = await self.create_match(
                    CreateMatchRequest(
                        white_team_id=white_id,
                        black_team_id=black_id,
                        initial_ms=req.initial_ms,
                        increment_ms=req.increment_ms,
                        untimed=req.untimed,
                        clock_start_mode=req.clock_start_mode,
                        metadata={"round": round_label, "format": "round_robin"},
                    )
                )
                created.append(res.match.match_id)
            rotation = [rotation[0], rotation[-1], *rotation[1:-1]]

        return {
            "round_prefix": req.round_prefix,
            "matches_created": created,
            "bye_team_id": None,
        }

    async def create_swiss_round(self, req: SwissRequest) -> dict:
        valid_ids = self._active_team_ids(req.team_ids)
        points_by_team: dict[str, float] = {tid: 0.0 for tid in valid_ids}
        played_against: dict[str, set[str]] = {tid: set() for tid in valid_ids}

        for s in self.sessions.values():
            if s.is_tiebreak or s.deleted_at_iso:
                continue
            w_id, b_id = s.white_team_id, s.black_team_id
            if w_id in played_against and b_id in played_against:
                played_against[w_id].add(b_id)
                played_against[b_id].add(w_id)
            if s.status == MatchStatus.COMPLETED:
                if s.winner == "white":
                    if w_id in points_by_team:
                        points_by_team[w_id] += self.scoring.win_points
                    if b_id in points_by_team:
                        points_by_team[b_id] += self.scoring.loss_points
                elif s.winner == "black":
                    if b_id in points_by_team:
                        points_by_team[b_id] += self.scoring.win_points
                    if w_id in points_by_team:
                        points_by_team[w_id] += self.scoring.loss_points
                elif s.winner == "draw":
                    if w_id in points_by_team:
                        points_by_team[w_id] += self.scoring.draw_points
                    if b_id in points_by_team:
                        points_by_team[b_id] += self.scoring.draw_points

        ordered = sorted(valid_ids, key=lambda tid: -points_by_team[tid])
        bye_team_id = ordered.pop() if len(ordered) % 2 == 1 else None

        unpaired = list(ordered)
        pairs: list[tuple[str, str]] = []
        while len(unpaired) >= 2:
            first = unpaired.pop(0)
            opp_idx = next((idx for idx, cand in enumerate(unpaired) if cand not in played_against[first]), 0)
            second = unpaired.pop(opp_idx)
            pairs.append((first, second))

        created = []
        for idx, (white_id, black_id) in enumerate(pairs):
            w_id, b_id = (white_id, black_id) if idx % 2 == 0 else (black_id, white_id)
            res = await self.create_match(
                CreateMatchRequest(
                    white_team_id=w_id,
                    black_team_id=b_id,
                    initial_ms=req.initial_ms,
                    increment_ms=req.increment_ms,
                    untimed=req.untimed,
                    clock_start_mode=req.clock_start_mode,
                    metadata={"round": req.round_name, "format": "swiss"},
                )
            )
            created.append(res.match.match_id)

        return {
            "round_name": req.round_name,
            "matches_created": created,
            "bye_team_id": bye_team_id,
        }

    def lookup_code(self, code: str) -> dict:
        cleaned = code.strip()
        if cleaned in self.sessions:
            return {"type": "match", "match_id": cleaned, "side": None}
        for s in self.sessions.values():
            if s.is_tiebreak:
                continue
            if not s.white_team_id and s.white_passcode and secrets.compare_digest(cleaned, s.white_passcode):
                return {"type": "passcode", "match_id": s.match_id, "side": "white"}
            if not s.black_team_id and s.black_passcode and secrets.compare_digest(cleaned, s.black_passcode):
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
        task = session.timeout_task
        session.timeout_task = None
        if task and not task.done() and task is not asyncio.current_task(loop=task.get_loop()):
            task.cancel()

    def _schedule_timeout(self, session: MatchSession) -> None:
        self._cancel_timeout(session)
        if session.status != MatchStatus.ACTIVE:
            return
        rem_sec = session.clock.remaining_active_seconds()
        if rem_sec is None:
            return

        async def _watchdog() -> None:
            parent_to_notify: Optional[MatchSession] = None
            new_blitz: Optional[MatchSession] = None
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
                    parent_to_notify, new_blitz = self._apply_timeout_locked(session, flagged_side)
                await self._notify_resolution(session, parent_to_notify, new_blitz, fallback_reason="timeout")
            except asyncio.CancelledError:
                return

        session.timeout_task = asyncio.create_task(_watchdog())

    def _resolve_actor_side(self, session: MatchSession, token: Optional[str]) -> Optional[Literal["white", "black"]]:
        team = self.resolve_team_by_key(token)
        team_id = team["team_id"] if team else None
        return session.resolve_side(token, team_id_lookup=team_id)

    def _schedule_hf_upload(self, session: MatchSession) -> None:
        if session.is_tiebreak or not self.hf_sync.enabled or session.status != MatchStatus.COMPLETED:
            return
        state_dict = session.to_state_response(include_moves=True).model_dump()
        tc = "-" if session.clock.untimed else f"{session.clock.initial_ms // 1000}+{session.clock.increment_ms // 1000}"
        date_str = session.created_at_iso[:10].replace("-", ".")
        pgn_str = session.engine.export_pgn(
            match_id=session.match_id,
            white_name=session.white_name or "White",
            black_name=session.black_name or "Black",
            result=session.result or "*",
            termination=session.termination,
            time_control=tc,
            date_str=date_str,
            moves=list(session.moves),
        )
        all_results = [r.model_dump() for r in self.get_results_log()]
        asyncio.create_task(
            self.hf_sync.upload_completed_match(
                match_id=session.match_id,
                match_state=state_dict,
                pgn_str=pgn_str,
                all_results=all_results,
            )
        )

    async def _notify_resolution(
        self,
        session: MatchSession,
        parent_session: Optional[MatchSession],
        new_blitz: Optional[MatchSession],
        *,
        fallback_reason: str = "timeout",
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        if session.status == MatchStatus.COMPLETED:
            payload = dict(extra or {})
            payload.setdefault("reason", _termination_value(session.termination) or fallback_reason)
            await self._notify(session, "game_over", payload)
        elif new_blitz is not None:
            payload = dict(extra or {})
            payload["tiebreak_match_id"] = new_blitz.match_id
            await self._notify(session, "tiebreak_started", payload)
        await self._notify_tiebreak_updates(parent_session, new_blitz)

    async def _notify_tiebreak_updates(
        self,
        parent_session: Optional[MatchSession],
        new_blitz: Optional[MatchSession],
    ) -> None:
        if parent_session is None:
            return
        if parent_session.status == MatchStatus.COMPLETED:
            await self._notify(
                parent_session,
                "game_over",
                {"reason": _termination_value(parent_session.termination)},
            )
        elif new_blitz is not None:
            await self._notify(
                parent_session,
                "tiebreak_started",
                {"tiebreak_match_id": new_blitz.match_id},
            )

    def _create_blitz_tiebreak_locked(self, main_session: MatchSession, tiebreak_round: int) -> MatchSession:
        match_id = f"m_{secrets.token_hex(4)}"
        while match_id in self.sessions:
            match_id = f"m_{secrets.token_hex(4)}"

        swap_colors = tiebreak_round % 2 == 0
        if swap_colors:
            color_map: dict[str, Literal["white", "black"]] = {"white": "black", "black": "white"}
            w_name, b_name = main_session.black_name, main_session.white_name
            w_team, b_team = main_session.black_team_id, main_session.white_team_id
            w_type, b_type = main_session.black_type, main_session.white_type
            w_joined, b_joined = main_session.black_joined, main_session.white_joined
            w_tok, b_tok = main_session.black_token, main_session.white_token
            w_pass, b_pass = main_session.black_passcode, main_session.white_passcode
        else:
            color_map = {"white": "white", "black": "black"}
            w_name, b_name = main_session.white_name, main_session.black_name
            w_team, b_team = main_session.white_team_id, main_session.black_team_id
            w_type, b_type = main_session.white_type, main_session.black_type
            w_joined, b_joined = main_session.white_joined, main_session.black_joined
            w_tok, b_tok = main_session.white_token, main_session.black_token
            w_pass, b_pass = main_session.white_passcode, main_session.black_passcode

        blitz_session = MatchSession(
            match_id=match_id,
            engine=ChessEngine(),
            clock=ChessClock(
                initial_ms=_BLITZ_TIEBREAK_INITIAL_MS,
                increment_ms=_BLITZ_TIEBREAK_INCREMENT_MS,
                untimed=False,
            ),
            clock_start_mode=main_session.clock_start_mode,
            auto_claim_draw=main_session.auto_claim_draw,
            white_name=w_name,
            black_name=b_name,
            white_team_id=w_team,
            black_team_id=b_team,
            white_type=w_type,
            black_type=b_type,
            white_joined=w_joined,
            black_joined=b_joined,
            white_token=w_tok,
            black_token=b_tok,
            white_passcode=w_pass,
            black_passcode=b_pass,
            is_public_join=main_session.is_public_join,
            admin_token=main_session.admin_token,
            status=MatchStatus.ACTIVE if (w_joined and b_joined) else MatchStatus.WAITING,
            metadata=dict(main_session.metadata) if main_session.metadata else None,
            parent_match_id=main_session.match_id,
            tiebreak_round=tiebreak_round,
            tiebreak_color_map=color_map,
        )
        self.sessions[match_id] = blitz_session
        if blitz_session.status == MatchStatus.ACTIVE and blitz_session.clock_start_mode == ClockStartMode.BOTH_JOINED:
            blitz_session.clock.start(blitz_session.engine.turn)
            self._schedule_timeout(blitz_session)
        return blitz_session

    def _finalize_decisive_locked(
        self,
        session: MatchSession,
        winner: Literal["white", "black"],
        termination: TerminationReason,
        move: Optional[MoveRecord] = None,
    ) -> Optional[MatchSession]:
        session.status = MatchStatus.COMPLETED
        session.winner = winner
        session.result = "1-0" if winner == "white" else "0-1"
        session.termination = termination
        session.outcome_ply = session.engine.ply
        session.draw_offered_by = None
        session.clock.stop()
        self._cancel_timeout(session)
        session.updated_at_iso = utc_now_iso()
        self._persist(session, move=move)

        if not session.is_tiebreak:
            self._schedule_hf_upload(session)
            return None

        main_session = self.sessions.get(session.parent_match_id or "")
        if main_session is None:
            return None

        main_winner: Literal["white", "black"] = (session.tiebreak_color_map or {}).get(winner, winner)
        main_session.status = MatchStatus.COMPLETED
        main_session.winner = main_winner
        main_session.result = "1-0" if main_winner == "white" else "0-1"
        main_session.termination = _blitz_termination(termination)
        main_session.outcome_ply = session.engine.ply
        main_session.tiebreak_match_id = session.match_id
        main_session.draw_offered_by = None
        main_session.clock.stop()
        self._cancel_timeout(main_session)
        main_session.updated_at_iso = utc_now_iso()
        self._persist(main_session)
        self._schedule_hf_upload(main_session)
        return main_session

    def _resolve_draw_locked(
        self,
        session: MatchSession,
        draw_reason: TerminationReason,
        move: Optional[MoveRecord] = None,
    ) -> tuple[Optional[MatchSession], Optional[MatchSession]]:
        session.draw_offered_by = None
        session.clock.stop()
        self._cancel_timeout(session)
        now = utc_now_iso()
        session.updated_at_iso = now

        if not session.is_tiebreak:
            w_cp = session.engine.white_capture_points
            b_cp = session.engine.black_capture_points
            if w_cp != b_cp:
                winner: Literal["white", "black"] = "white" if w_cp > b_cp else "black"
                session.status = MatchStatus.COMPLETED
                session.winner = winner
                session.result = "1-0" if winner == "white" else "0-1"
                session.termination = TerminationReason.CAPTURE_POINTS
                session.outcome_ply = session.engine.ply
                self._persist(session, move=move)
                self._schedule_hf_upload(session)
                return None, None

            blitz = self._create_blitz_tiebreak_locked(session, tiebreak_round=1)
            session.tiebreak_match_id = blitz.match_id
            self._persist(session, move=move)
            self._persist(blitz)
            return None, blitz

        session.status = MatchStatus.COMPLETED
        session.winner = "draw"
        session.result = "1/2-1/2"
        session.termination = draw_reason
        session.outcome_ply = session.engine.ply
        self._persist(session, move=move)

        main_session = self.sessions.get(session.parent_match_id or "")
        if main_session is None:
            return None, None

        next_blitz = self._create_blitz_tiebreak_locked(main_session, tiebreak_round=session.tiebreak_round + 1)
        main_session.tiebreak_match_id = next_blitz.match_id
        main_session.updated_at_iso = now
        self._persist(main_session)
        self._persist(next_blitz)
        return main_session, next_blitz

    @staticmethod
    def _ensure_unarchived(session: MatchSession) -> None:
        if session.deleted_at_iso:
            raise EngineError("MATCH_ARCHIVED", "Restore the archived match before modifying it.", status_code=409)

    def _ensure_playable_locked(self, session: MatchSession, waiting_msg: str, finished_msg: str) -> None:
        self._ensure_unarchived(session)
        if session.status == MatchStatus.WAITING:
            raise EngineError("MATCH_NOT_STARTED", waiting_msg, status_code=409)
        if session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED):
            raise EngineError("GAME_OVER", finished_msg, status_code=409)
        if session.tiebreak_match_id and not session.is_tiebreak:
            raise EngineError(
                "GAME_OVER",
                f"Main game already ended in a draw; play active tiebreak match '{session.tiebreak_match_id}'.",
                status_code=409,
            )

    def _apply_timeout_locked(
        self,
        session: MatchSession,
        flagged_side: Literal["white", "black"],
    ) -> tuple[Optional[MatchSession], Optional[MatchSession]]:
        session.clock.stop()
        if flagged_side == "white":
            session.clock.white_ms = 0
        else:
            session.clock.black_ms = 0

        opponent: Literal["white", "black"] = "black" if flagged_side == "white" else "white"
        if session.engine.has_insufficient_material_for(opponent):
            return self._resolve_draw_locked(session, TerminationReason.TIMEOUT_INSUFFICIENT_MATERIAL)
        parent_to_notify = self._finalize_decisive_locked(session, opponent, TerminationReason.TIMEOUT)
        return parent_to_notify, None

    def _check_live_flag_locked(
        self, session: MatchSession
    ) -> tuple[bool, Optional[MatchSession], Optional[MatchSession]]:
        if session.deleted_at_iso or session.status != MatchStatus.ACTIVE or (session.tiebreak_match_id and not session.is_tiebreak):
            return False, None, None
        flagged = session.clock.is_flagged()
        if flagged is not None:
            parent_to_notify, new_blitz = self._apply_timeout_locked(session, flagged)
            return True, parent_to_notify, new_blitz
        return False, None, None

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

        white_name = req.white_name
        black_name = req.black_name
        white_team_id = req.white_team_id
        black_team_id = req.black_team_id

        if white_team_id:
            t_w = self.teams.get(white_team_id)
            if not t_w:
                raise EngineError("TEAM_NOT_FOUND", f"White team '{white_team_id}' not found.", status_code=404)
            white_name = t_w["team_name"]
        if black_team_id:
            t_b = self.teams.get(black_team_id)
            if not t_b:
                raise EngineError("TEAM_NOT_FOUND", f"Black team '{black_team_id}' not found.", status_code=404)
            black_name = t_b["team_name"]

        # A registered team reserves its seat until it authenticates via join_match.
        white_joined = white_name is not None and not white_team_id
        black_joined = black_name is not None and not black_team_id
        white_type: SeatType = "open" if not (white_name or req.white_passcode) else req.white_type
        black_type: SeatType = "open" if not (black_name or req.black_passcode) else req.black_type

        white_token = _new_token("wht") if not white_team_id and (white_joined or req.white_passcode) else None
        black_token = _new_token("blk") if not black_team_id and (black_joined or req.black_passcode) else None
        white_passcode = None if white_team_id else (req.white_passcode or (_new_passcode("white") if white_joined and not req.is_public_join else None))
        black_passcode = None if black_team_id else (req.black_passcode or (_new_passcode("black") if black_joined and not req.is_public_join else None))

        both_joined = white_joined and black_joined
        status = MatchStatus.ACTIVE if both_joined else MatchStatus.WAITING

        session = MatchSession(
            match_id=match_id,
            engine=engine,
            clock=clock,
            clock_start_mode=req.clock_start_mode,
            auto_claim_draw=req.auto_claim_draw,
            white_name=white_name,
            black_name=black_name,
            white_team_id=white_team_id,
            black_team_id=black_team_id,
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

    async def join_match(
        self,
        match_id: str,
        req: JoinMatchRequest,
        player_token: Optional[str] = None,
    ) -> JoinMatchResponse:
        session = self.get_session(match_id)
        async with session.lock:
            self._ensure_unarchived(session)
            if session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED):
                raise EngineError("GAME_OVER", "Cannot join a finished match.", status_code=409)

            if player_token:
                existing_side = session.resolve_side(player_token)
                if existing_side is not None:
                    if req.side not in ("auto", "random", existing_side):
                        raise EngineError("ALREADY_JOINED", "You have already joined this match.", status_code=409)
                    existing_token = session.white_token if existing_side == "white" else session.black_token
                    return JoinMatchResponse(
                        match=session.to_state_response(include_moves=True),
                        side=existing_side,
                        player_token=existing_token or player_token,
                    )

            chosen_side: Optional[Literal["white", "black"]] = None
            unlocked_by_passcode = False
            team = self.resolve_team_by_key(req.team_key) if req.team_key else None
            if req.team_key and not team:
                raise EngineError("INVALID_TEAM_KEY", "Invalid team_key.", status_code=401)

            if req.passcode:
                if not session.white_team_id and session.white_passcode and secrets.compare_digest(req.passcode, session.white_passcode):
                    chosen_side = "white"
                    unlocked_by_passcode = True
                elif not session.black_team_id and session.black_passcode and secrets.compare_digest(req.passcode, session.black_passcode):
                    chosen_side = "black"
                    unlocked_by_passcode = True
                else:
                    raise EngineError("INVALID_PASSCODE", "Invalid passcode for this match.", status_code=401)
            elif team:
                existing_team_side: Optional[Literal["white", "black"]] = None
                if session.white_team_id == team["team_id"]:
                    existing_team_side = "white"
                elif session.black_team_id == team["team_id"]:
                    existing_team_side = "black"

                # Team key can unlock its assigned seat OR claim an open seat (never both seats)
                if existing_team_side is not None:
                    if req.side not in ("auto", "random", existing_team_side):
                        raise EngineError("ALREADY_JOINED", "Your team has already joined this match.", status_code=409)
                    chosen_side = existing_team_side
                    unlocked_by_passcode = True
                elif req.side == "white" and not session.white_joined and not session.white_team_id:
                    chosen_side = "white"
                elif req.side == "black" and not session.black_joined and not session.black_team_id:
                    chosen_side = "black"
                elif req.side in ("auto", "random"):
                    open_sides: list[Literal["white", "black"]] = []
                    if not session.white_joined and not session.white_team_id:
                        open_sides.append("white")
                    if not session.black_joined and not session.black_team_id:
                        open_sides.append("black")
                    if not open_sides:
                        raise EngineError("SEAT_TAKEN", "No open seats available for your team.", status_code=409)
                    chosen_side = open_sides[0] if req.side == "auto" else secrets.choice(open_sides)
                else:
                    raise EngineError("SEAT_TAKEN", "Requested seat is not available for your team.", status_code=409)
            else:
                if req.side == "white":
                    if session.white_joined:
                        raise EngineError("SEAT_TAKEN", "White seat is already occupied.", status_code=409)
                    if session.white_team_id:
                        raise EngineError("TEAM_KEY_REQUIRED", "White seat requires its assigned team_key.", status_code=401)
                    if session.white_passcode and not session.is_public_join and session.white_type != "open":
                        raise EngineError("PASSCODE_REQUIRED", "White seat requires a passcode or team_key.", status_code=401)
                    chosen_side = "white"
                elif req.side == "black":
                    if session.black_joined:
                        raise EngineError("SEAT_TAKEN", "Black seat is already occupied.", status_code=409)
                    if session.black_team_id:
                        raise EngineError("TEAM_KEY_REQUIRED", "Black seat requires its assigned team_key.", status_code=401)
                    if session.black_passcode and not session.is_public_join and session.black_type != "open":
                        raise EngineError("PASSCODE_REQUIRED", "Black seat requires a passcode or team_key.", status_code=401)
                    chosen_side = "black"
                else:
                    open_sides = []
                    if not session.white_joined and not session.white_team_id and (session.is_public_join or session.white_type == "open" or not session.white_passcode):
                        open_sides.append("white")
                    if not session.black_joined and not session.black_team_id and (session.is_public_join or session.black_type == "open" or not session.black_passcode):
                        open_sides.append("black")
                    if not open_sides:
                        raise EngineError("PASSCODE_REQUIRED", "No public open seats available; passcode or team_key required.", status_code=401)
                    chosen_side = secrets.choice(open_sides)

            was_joined_on_side = session.white_joined if chosen_side == "white" else session.black_joined
            was_waiting = session.status == MatchStatus.WAITING

            if chosen_side == "white":
                token = session.white_token or _new_token("wht")
                session.white_token = token
                if team:
                    session.white_team_id = team["team_id"]
                    session.white_passcode = None
                    session.white_name = team["team_name"]
                elif req.player_name and (not session.white_joined or not unlocked_by_passcode):
                    session.white_name = req.player_name
                elif not session.white_name:
                    session.white_name = req.player_name or "White"
                session.white_joined = True
            else:
                token = session.black_token or _new_token("blk")
                session.black_token = token
                if team:
                    session.black_team_id = team["team_id"]
                    session.black_passcode = None
                    session.black_name = team["team_name"]
                elif req.player_name and (not session.black_joined or not unlocked_by_passcode):
                    session.black_name = req.player_name
                elif not session.black_name:
                    session.black_name = req.player_name or "Black"
                session.black_joined = True

            just_started = was_waiting and session.white_joined and session.black_joined
            if just_started:
                session.status = MatchStatus.ACTIVE
                if session.clock_start_mode == ClockStartMode.BOTH_JOINED and not session.clock.running:
                    session.clock.start(session.engine.turn)
                    self._schedule_timeout(session)

            if not was_joined_on_side or just_started:
                session.updated_at_iso = utc_now_iso()
                self._persist(session)

        display_name = session.white_name if chosen_side == "white" else session.black_name
        if not was_joined_on_side:
            await self._notify(session, "player_joined", {"side": chosen_side, "player_name": display_name})
        if just_started:
            await self._notify(
                session,
                "match_started",
                {"white": session.white_name, "black": session.black_name},
            )
        return JoinMatchResponse(
            match=session.to_state_response(include_moves=True),
            side=chosen_side,
            player_token=token,
        )

    async def _sync_active_tiebreak_flag(self, session: MatchSession) -> None:
        if session.is_tiebreak or session.status != MatchStatus.ACTIVE or not session.tiebreak_match_id:
            return
        tb = self.sessions.get(session.tiebreak_match_id)
        if not tb or tb.status != MatchStatus.ACTIVE:
            return
        async with tb.lock:
            tb_timed_out, parent_to_notify, new_blitz = self._check_live_flag_locked(tb)
        if tb_timed_out:
            await self._notify_resolution(tb, parent_to_notify, new_blitz, fallback_reason="timeout")

    async def get_state(self, match_id: str, include_moves: bool = True) -> MatchStateResponse:
        session = self.sessions.get(match_id)
        if not session:
            # Fallback to HF Dataset historical archive
            if self.hf_sync.repo_id:
                raw = self.hf_sync.download_json_sync(f"matches/{match_id}.json")
                if isinstance(raw, dict):
                    return MatchStateResponse(**raw)
            raise EngineError("MATCH_NOT_FOUND", f"Match '{match_id}' not found.", status_code=404)
        await self._sync_active_tiebreak_flag(session)
        async with session.lock:
            timed_out, parent_to_notify, new_blitz = self._check_live_flag_locked(session)
            state = session.to_state_response(include_moves=include_moves)
        if timed_out:
            await self._notify_resolution(session, parent_to_notify, new_blitz, fallback_reason="timeout")
        return state

    async def wait_for_update(self, match_id: str, since_ply: int, timeout: float) -> MatchStateResponse:
        session = self.get_session(match_id)
        clamped_timeout = max(0.5, min(timeout, settings.max_long_poll_timeout))

        await self._sync_active_tiebreak_flag(session)
        async with session.lock:
            _, parent_to_notify, new_blitz = self._check_live_flag_locked(session)
            ready = (
                session.engine.ply > since_ply
                or session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED)
                or (session.tiebreak_match_id is not None and not session.is_tiebreak)
            )
            state = session.to_state_response(include_moves=True) if ready else None
        await self._notify_tiebreak_updates(parent_to_notify, new_blitz)
        if state is not None:
            return state

        async with session.condition:
            try:
                await asyncio.wait_for(
                    session.condition.wait_for(
                        lambda: session.engine.ply > since_ply
                        or session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED)
                        or (session.tiebreak_match_id is not None and not session.is_tiebreak)
                    ),
                    timeout=clamped_timeout,
                )
            except asyncio.TimeoutError:
                pass

        await self._sync_active_tiebreak_flag(session)
        async with session.lock:
            _, parent_to_notify, new_blitz = self._check_live_flag_locked(session)
            state = session.to_state_response(include_moves=True)
        await self._notify_tiebreak_updates(parent_to_notify, new_blitz)
        return state

    async def submit_move(
        self,
        match_id: str,
        token: Optional[str],
        move_str: str,
        expected_ply: Optional[int] = None,
    ) -> MatchStateResponse:
        session = self.get_session(match_id)
        parent_to_notify: Optional[MatchSession] = None
        new_blitz: Optional[MatchSession] = None
        async with session.lock:
            self._ensure_unarchived(session)
            timed_out, parent_to_notify, new_blitz = self._check_live_flag_locked(session)
            if timed_out:
                await self._notify_resolution(session, parent_to_notify, new_blitz, fallback_reason="timeout")
                raise EngineError("GAME_OVER", "Match has already ended on time.", status_code=409)

            self._ensure_playable_locked(
                session,
                "Both players must join before moves can be played.",
                "Match is already finished.",
            )

            actor_side = self._resolve_actor_side(session, token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token or team_key is required to submit a move.", status_code=401)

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
                parent_to_notify, new_blitz = self._apply_timeout_locked(session, actor_side)
                await self._notify_resolution(session, parent_to_notify, new_blitz, fallback_reason="timeout")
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
            session.undo_requested_by = None
            session.updated_at_iso = now_iso
            if outcome.is_game_over:
                if outcome.winner in ("white", "black") and outcome.termination is not None:
                    parent_to_notify = self._finalize_decisive_locked(session, outcome.winner, outcome.termination, move=move_rec)
                elif outcome.termination is not None:
                    parent_to_notify, new_blitz = self._resolve_draw_locked(session, outcome.termination, move=move_rec)
                state = session.to_state_response(include_moves=True)
            else:
                self._schedule_timeout(session)
                state = session.to_state_response(include_moves=True)
                # Persist the accepted move and position in one SQLite transaction.
                self._persist(session, move=move_rec, state=state)
                state = state.model_copy(update={"clock": session.clock.snapshot()})
            if session.status == MatchStatus.COMPLETED:
                event_name = "game_over"
            elif new_blitz is not None:
                event_name = "tiebreak_started"
            else:
                event_name = "move_made"

        extra: dict[str, Any] = {"move": move_rec.model_dump()}
        if new_blitz is not None:
            extra["tiebreak_match_id"] = new_blitz.match_id
        await self._notify(session, event_name, extra)
        await self._notify_tiebreak_updates(parent_to_notify, new_blitz)
        return state

    async def resign(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        parent_to_notify: Optional[MatchSession] = None
        new_blitz: Optional[MatchSession] = None
        async with session.lock:
            self._ensure_unarchived(session)
            timed_out, parent_to_notify, new_blitz = self._check_live_flag_locked(session)
            if timed_out:
                state = session.to_state_response(include_moves=True)
                await self._notify_resolution(session, parent_to_notify, new_blitz, fallback_reason="timeout")
                return state
            self._ensure_playable_locked(
                session,
                "Can only resign an active match.",
                "Can only resign an active match.",
            )

            actor_side = self._resolve_actor_side(session, token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token or team_key is required to resign.", status_code=401)

            winner: Literal["white", "black"] = "black" if actor_side == "white" else "white"
            parent_to_notify = self._finalize_decisive_locked(session, winner, TerminationReason.RESIGNATION)
            state = session.to_state_response(include_moves=True)

        await self._notify(session, "game_over", {"reason": "resignation", "resigned_by": actor_side})
        await self._notify_tiebreak_updates(parent_to_notify, None)
        return state

    async def offer_or_accept_draw(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        parent_to_notify: Optional[MatchSession] = None
        new_blitz: Optional[MatchSession] = None
        async with session.lock:
            self._ensure_unarchived(session)
            timed_out, parent_to_notify, new_blitz = self._check_live_flag_locked(session)
            if timed_out:
                state = session.to_state_response(include_moves=True)
                await self._notify_resolution(session, parent_to_notify, new_blitz, fallback_reason="timeout")
                return state
            self._ensure_playable_locked(
                session,
                "Can only offer/accept a draw in an active match.",
                "Can only offer/accept a draw in an active match.",
            )

            actor_side = self._resolve_actor_side(session, token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token or team_key is required.", status_code=401)

            opponent: Literal["white", "black"] = "black" if actor_side == "white" else "white"
            if session.draw_offered_by == opponent:
                parent_to_notify, new_blitz = self._resolve_draw_locked(session, TerminationReason.AGREEMENT)
                event_name = "game_over" if session.status == MatchStatus.COMPLETED else "tiebreak_started"
            else:
                session.draw_offered_by = actor_side
                session.updated_at_iso = utc_now_iso()
                self._persist(session)
                event_name = "draw_offered"

            state = session.to_state_response(include_moves=True)

        extra: dict[str, Any] = {"by": actor_side}
        if new_blitz is not None:
            extra["tiebreak_match_id"] = new_blitz.match_id
        await self._notify(session, event_name, extra)
        await self._notify_tiebreak_updates(parent_to_notify, new_blitz)
        return state

    async def claim_draw(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        parent_to_notify: Optional[MatchSession] = None
        new_blitz: Optional[MatchSession] = None
        async with session.lock:
            self._ensure_unarchived(session)
            timed_out, parent_to_notify, new_blitz = self._check_live_flag_locked(session)
            if timed_out:
                state = session.to_state_response(include_moves=True)
                await self._notify_resolution(session, parent_to_notify, new_blitz, fallback_reason="timeout")
                return state
            self._ensure_playable_locked(session, "Match is not active.", "Match is not active.")

            actor_side = self._resolve_actor_side(session, token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token or team_key is required.", status_code=401)

            if actor_side != session.engine.turn:
                raise EngineError("NOT_YOUR_TURN", "Only the player to move may claim a draw.", status_code=409)

            reason = session.engine.claim_draw_reason()
            if reason is None:
                raise EngineError(
                    "DRAW_NOT_AVAILABLE",
                    "Neither threefold repetition nor fifty-move rule applies.",
                    status_code=409,
                )

            parent_to_notify, new_blitz = self._resolve_draw_locked(session, reason)
            event_name = "game_over" if session.status == MatchStatus.COMPLETED else "tiebreak_started"
            state = session.to_state_response(include_moves=True)

        extra: dict[str, Any] = {"reason": reason.value, "claimed_by": actor_side}
        if new_blitz is not None:
            extra["tiebreak_match_id"] = new_blitz.match_id
        await self._notify(session, event_name, extra)
        await self._notify_tiebreak_updates(parent_to_notify, new_blitz)
        return state

    def _apply_undo_locked(self, session: MatchSession) -> MoveRecord:
        if not session.moves or session.engine.ply == 0:
            raise EngineError("NO_MOVES_TO_UNDO", "There are no moves to undo.", status_code=409)

        undone = session.moves.pop()
        session.engine.pop_move()
        self.storage.delete_move(session.match_id, undone.ply)
        session.draw_offered_by = None
        session.undo_requested_by = None

        if session.status == MatchStatus.COMPLETED:
            session.status = MatchStatus.ACTIVE
            session.result = "*"
            session.winner = None
            session.termination = None
            session.outcome_ply = None

        if not session.clock.untimed:
            prev_same_side = next((m for m in reversed(session.moves) if m.side == undone.side), None)
            restored_ms = (
                prev_same_side.clock_after_ms
                if (prev_same_side is not None and prev_same_side.clock_after_ms is not None)
                else session.clock.initial_ms
            )
            if undone.side == "white":
                session.clock.white_ms = restored_ms
            else:
                session.clock.black_ms = restored_ms

            if len(session.moves) == 0 and session.clock_start_mode == ClockStartMode.FIRST_MOVE:
                session.clock.stop()
                session.clock.white_ms = session.clock.initial_ms
                session.clock.black_ms = session.clock.initial_ms
                self._cancel_timeout(session)
            else:
                session.clock.start(session.engine.turn)
                self._schedule_timeout(session)
        else:
            session.clock.stop()
            self._cancel_timeout(session)

        session.updated_at_iso = utc_now_iso()
        self._persist(session)
        return undone

    async def undo_move(
        self,
        match_id: str,
        token: Optional[str],
        opponent_token: Optional[str] = None,
    ) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            self._ensure_unarchived(session)
            if session.status == MatchStatus.WAITING:
                raise EngineError("MATCH_NOT_STARTED", "Match has not started yet.", status_code=409)
            if session.status == MatchStatus.ABORTED:
                raise EngineError("GAME_OVER", "Cannot undo an aborted match.", status_code=409)
            if session.tiebreak_match_id and not session.is_tiebreak:
                raise EngineError(
                    "GAME_OVER",
                    f"Cannot undo main game after tiebreak '{session.tiebreak_match_id}' has started.",
                    status_code=409,
                )
            is_admin = session.is_admin(token) or bool(
                settings.admin_api_key and token and secrets.compare_digest(token, settings.admin_api_key)
            )
            actor_side = self._resolve_actor_side(session, token)
            second_side = self._resolve_actor_side(session, opponent_token) if opponent_token else None
            if not is_admin and actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token or team_key is required to undo.", status_code=401)

            if not session.moves or session.engine.ply == 0:
                raise EngineError("NO_MOVES_TO_UNDO", "There are no moves to undo.", status_code=409)

            controls_both = is_admin or (
                actor_side is not None and second_side is not None and actor_side != second_side
            )

            undone_rec: Optional[MoveRecord] = None
            if controls_both:
                undone_rec = self._apply_undo_locked(session)
                event_name = "move_undone"
                extra: dict[str, Any] = {"undone_move": undone_rec.model_dump(), "by": actor_side or "admin"}
            else:
                assert actor_side is not None
                opponent: Literal["white", "black"] = "black" if actor_side == "white" else "white"
                if session.undo_requested_by == opponent:
                    undone_rec = self._apply_undo_locked(session)
                    event_name = "move_undone"
                    extra = {"undone_move": undone_rec.model_dump(), "by": actor_side}
                else:
                    session.undo_requested_by = actor_side
                    session.updated_at_iso = utc_now_iso()
                    self._persist(session)
                    event_name = "undo_requested"
                    extra = {"by": actor_side}

            state = session.to_state_response(include_moves=True)

        await self._notify(session, event_name, extra)
        return state

    def _abort_session(self, session: MatchSession, now: str) -> None:
        session.status = MatchStatus.ABORTED
        session.result = "*"
        session.winner = None
        session.termination = TerminationReason.ABORTED
        session.draw_offered_by = None
        session.undo_requested_by = None
        session.clock.stop()
        self._cancel_timeout(session)
        session.updated_at_iso = now
        self._persist(session)

    async def abort_match(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        related = None
        async with session.lock:
            self._ensure_unarchived(session)
            if session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED):
                raise EngineError("GAME_OVER", "Match is already finished.", status_code=409)
            is_admin = session.is_admin(token) or bool(
                settings.admin_api_key and token and secrets.compare_digest(token, settings.admin_api_key)
            )
            if not (is_admin or self._resolve_actor_side(session, token) is not None):
                raise EngineError("UNAUTHORIZED", "Admin or player token required to abort.", status_code=401)
            if not is_admin and (session.engine.ply >= 2 or session.is_tiebreak or session.tiebreak_match_id):
                raise EngineError("CANNOT_ABORT", "Only an organizer may abort a started match or linked tiebreak; resign instead.", status_code=409)

            if session.is_tiebreak:
                parent = self.sessions.get(session.parent_match_id)
                if parent and parent.tiebreak_match_id == session.match_id and parent.status == MatchStatus.ACTIVE:
                    related = parent
            elif session.tiebreak_match_id:
                child = self.sessions.get(session.tiebreak_match_id)
                if child and child.status in (MatchStatus.WAITING, MatchStatus.ACTIVE):
                    related = child

            now = utc_now_iso()
            self._abort_session(session, now)
            if related is not None:
                self._abort_session(related, now)
            state = session.to_state_response(include_moves=True)

        await self._notify(session, "game_over", {"reason": "aborted"})
        if related is not None:
            await self._notify(related, "game_over", {"reason": "aborted"})
        return state

    async def export_pgn(self, match_id: str) -> str:
        session = self.sessions.get(match_id)
        if not session:
            if self.hf_sync.repo_id:
                pgn_text = self.hf_sync.download_text_sync(f"pgn/{match_id}.pgn")
                if pgn_text:
                    return pgn_text + ("\n" if not pgn_text.endswith("\n") else "")
            raise EngineError("MATCH_NOT_FOUND", f"Match '{match_id}' not found.", status_code=404)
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
