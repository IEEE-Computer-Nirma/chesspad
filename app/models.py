"""Pydantic request, response, and domain models for the Chess Matchup API."""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator


class MatchStatus(str, Enum):
    WAITING = "waiting"
    ACTIVE = "active"
    COMPLETED = "completed"
    ABORTED = "aborted"


class TerminationReason(str, Enum):
    CHECKMATE = "checkmate"
    STALEMATE = "stalemate"
    INSUFFICIENT_MATERIAL = "insufficient_material"
    THREEFOLD_REPETITION = "threefold_repetition"
    FIVEFOLD_REPETITION = "fivefold_repetition"
    FIFTY_MOVES = "fifty_moves"
    SEVENTYFIVE_MOVES = "seventyfive_moves"
    TIMEOUT = "timeout"
    TIMEOUT_INSUFFICIENT_MATERIAL = "timeout_insufficient_material"
    RESIGNATION = "resignation"
    AGREEMENT = "agreement"
    ABORTED = "aborted"
    CAPTURE_POINTS = "capture_points"
    BLITZ_TIEBREAK_CHECKMATE = "blitz_tiebreak_checkmate"
    BLITZ_TIEBREAK_TIMEOUT = "blitz_tiebreak_timeout"
    BLITZ_TIEBREAK_RESIGNATION = "blitz_tiebreak_resignation"


class ClockStartMode(str, Enum):
    FIRST_MOVE = "first_move"
    BOTH_JOINED = "both_joined"


SeatType = Literal["agent", "human", "open"]


class RegisterTeamRequest(BaseModel):
    team_name: str = Field(..., min_length=2, max_length=40, description="Display name of the team.")

    @field_validator("team_name")
    @classmethod
    def clean_team_name(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if len(cleaned) < 2:
            raise ValueError("team_name must be at least 2 characters")
        return cleaned


class RegisterTeamResponse(BaseModel):
    team_id: str
    team_name: str
    team_key: str
    created_at_iso: str


class ScoringConfig(BaseModel):
    win_points: float = Field(default=1.0, ge=0.0, le=100.0)
    draw_points: float = Field(default=0.5, ge=0.0, le=100.0)
    loss_points: float = Field(default=0.0, ge=0.0, le=100.0)


class KnockoutRequest(BaseModel):
    team_ids: list[str] = Field(..., min_length=2)
    round_name: str = Field(default="Round 1", min_length=1, max_length=40)
    initial_ms: int = Field(default=300_000, ge=1_000, le=86_400_000)
    increment_ms: int = Field(default=0, ge=0, le=300_000)
    untimed: bool = Field(default=False)
    shuffle: bool = Field(default=True)
    clock_start_mode: ClockStartMode = Field(default=ClockStartMode.FIRST_MOVE)


class AdvanceKnockoutRequest(BaseModel):
    from_round: str = Field(..., min_length=1, max_length=40)
    to_round: str = Field(default="Round 2", min_length=1, max_length=40)
    initial_ms: int = Field(default=300_000, ge=1_000, le=86_400_000)
    increment_ms: int = Field(default=0, ge=0, le=300_000)
    untimed: bool = Field(default=False)
    clock_start_mode: ClockStartMode = Field(default=ClockStartMode.FIRST_MOVE)


class RoundRobinRequest(BaseModel):
    team_ids: list[str] = Field(..., min_length=2)
    round_prefix: str = Field(default="RR", min_length=1, max_length=30)
    initial_ms: int = Field(default=300_000, ge=1_000, le=86_400_000)
    increment_ms: int = Field(default=0, ge=0, le=300_000)
    untimed: bool = Field(default=False)
    clock_start_mode: ClockStartMode = Field(default=ClockStartMode.FIRST_MOVE)


class SwissRequest(BaseModel):
    team_ids: list[str] = Field(..., min_length=2)
    round_name: str = Field(default="Swiss R1", min_length=1, max_length=40)
    initial_ms: int = Field(default=300_000, ge=1_000, le=86_400_000)
    increment_ms: int = Field(default=0, ge=0, le=300_000)
    untimed: bool = Field(default=False)
    clock_start_mode: ClockStartMode = Field(default=ClockStartMode.FIRST_MOVE)


class TeamPublicInfo(BaseModel):
    team_id: str
    team_name: str
    created_at_iso: str
    is_deleted: bool = False


class VerifyTeamRequest(BaseModel):
    team_key: str = Field(..., min_length=4, max_length=128)


class ErrorResponse(BaseModel):
    code: str
    message: str
    detail: Optional[dict] = None


class CreateMatchRequest(BaseModel):
    white_team_id: Optional[str] = Field(default=None, max_length=64, description="Registered team_id for White.")
    black_team_id: Optional[str] = Field(default=None, max_length=64, description="Registered team_id for Black.")
    white_name: Optional[str] = Field(default=None, max_length=64, description="White player or bot name. Leave empty for open seat.")
    black_name: Optional[str] = Field(default=None, max_length=64, description="Black player or bot name. Leave empty for open seat.")
    white_type: SeatType = Field(default="agent", description="Seat type for White: agent, human, or open.")
    black_type: SeatType = Field(default="agent", description="Seat type for Black: agent, human, or open.")
    white_passcode: Optional[str] = Field(default=None, max_length=48, description="Optional memorable passcode for White.")
    black_passcode: Optional[str] = Field(default=None, max_length=48, description="Optional memorable passcode for Black.")
    is_public_join: bool = Field(default=False, description="Allow anyone to claim open seats without a passcode.")
    initial_ms: int = Field(default=300_000, ge=1_000, le=86_400_000, description="Initial clock per side in milliseconds.")
    increment_ms: int = Field(default=0, ge=0, le=300_000, description="Fischer increment per move in milliseconds.")
    untimed: bool = Field(default=False, description="If true, clocks are disabled.")
    start_fen: Optional[str] = Field(default=None, description="Optional custom starting FEN.")
    clock_start_mode: ClockStartMode = Field(default=ClockStartMode.FIRST_MOVE, description="When the clock begins ticking.")
    auto_claim_draw: bool = Field(default=False, description="Automatically draw on 3-fold repetition or 50-move rule.")
    metadata: Optional[dict] = Field(default=None, description="Optional arbitrary match metadata (e.g. tournament_id, model names).")

    @field_validator("white_name", "black_name", "white_passcode", "black_passcode")
    @classmethod
    def strip_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned if cleaned else None


class JoinMatchRequest(BaseModel):
    player_name: Optional[str] = Field(default=None, max_length=64, description="Display name of the joining player or bot.")
    side: Literal["white", "black", "random", "auto"] = Field(default="auto", description="Requested side or 'auto' when using a passcode.")
    passcode: Optional[str] = Field(default=None, max_length=48, description="Optional memorable passcode to unlock a seat.")
    team_key: Optional[str] = Field(default=None, max_length=128, description="Registered team_key to claim an open or assigned seat.")

    @field_validator("player_name", "passcode", "team_key")
    @classmethod
    def strip_player_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned if cleaned else None


class MoveRequest(BaseModel):
    move: str = Field(..., min_length=2, max_length=10, description="Move in UCI (e.g. e2e4, e7e8q) or SAN (e.g. Nf3, O-O).")
    expected_ply: Optional[int] = Field(default=None, ge=0, description="Optional optimistic concurrency check against current ply.")


class MoveRecord(BaseModel):
    ply: int
    move_number: int
    side: Literal["white", "black"]
    uci: str
    san: str
    fen_after: str
    elapsed_ms: int
    clock_after_ms: Optional[int]
    timestamp_iso: str


class ClockSnapshot(BaseModel):
    untimed: bool
    initial_ms: int
    increment_ms: int
    white_ms: int
    black_ms: int
    running: bool
    active_side: Optional[Literal["white", "black"]] = None
    server_monotonic_ms: int


class PlayerSlot(BaseModel):
    team_id: Optional[str] = None
    name: Optional[str] = None
    joined: bool = False
    seat_type: SeatType = "open"
    has_passcode: bool = False


class CapturePoints(BaseModel):
    white: int = 0
    black: int = 0


class MatchStateResponse(BaseModel):
    match_id: str
    status: MatchStatus
    result: Optional[Literal["1-0", "0-1", "1/2-1/2", "*"]] = "*"
    winner: Optional[Literal["white", "black", "draw"]] = None
    termination: Optional[Union[TerminationReason, str]] = None
    turn: Literal["white", "black"]
    ply: int
    fullmove_number: int
    fen: str
    start_fen: str
    in_check: bool
    is_checkmate: bool
    is_stalemate: bool
    can_claim_draw: bool
    draw_offered_by: Optional[Literal["white", "black"]] = None
    undo_requested_by: Optional[Literal["white", "black"]] = None
    clock_start_mode: ClockStartMode
    auto_claim_draw: bool
    white: PlayerSlot
    black: PlayerSlot
    clock: ClockSnapshot
    board_ascii: str = ""
    capture_points: CapturePoints = Field(default_factory=CapturePoints)
    legal_moves_uci: list[str]
    legal_moves_san: list[str] = Field(default_factory=list)
    last_move: Optional[MoveRecord] = None
    moves: list[MoveRecord] = Field(default_factory=list)
    created_at_iso: str
    updated_at_iso: str
    metadata: Optional[dict] = None
    tiebreak_match_id: Optional[str] = None
    parent_match_id: Optional[str] = None


class CreateMatchResponse(BaseModel):
    match: MatchStateResponse
    admin_token: str
    white_token: Optional[str] = None
    black_token: Optional[str] = None
    white_passcode: Optional[str] = None
    black_passcode: Optional[str] = None


class AdminMatchCredential(BaseModel):
    match_id: str
    round: Optional[str] = None
    status: MatchStatus
    white_name: Optional[str] = None
    black_name: Optional[str] = None
    white_type: SeatType
    black_type: SeatType
    white_passcode: Optional[str] = None
    black_passcode: Optional[str] = None
    white_token: Optional[str] = None
    black_token: Optional[str] = None
    created_at_iso: str
    is_deleted: bool = False


class JoinMatchResponse(BaseModel):
    match: MatchStateResponse
    side: Literal["white", "black"]
    player_token: str


class MatchSummaryResponse(BaseModel):
    match_id: str
    status: MatchStatus
    result: Optional[Literal["1-0", "0-1", "1/2-1/2", "*"]] = "*"
    winner: Optional[Literal["white", "black", "draw"]] = None
    winner_name: Optional[str] = None
    termination: Optional[Union[TerminationReason, str]] = None
    turn: Literal["white", "black"]
    ply: int
    white: PlayerSlot
    black: PlayerSlot
    untimed: bool
    initial_ms: int
    increment_ms: int
    white_ms: int
    black_ms: int
    capture_points: CapturePoints = Field(default_factory=CapturePoints)
    created_at_iso: str
    updated_at_iso: str
    metadata: Optional[dict] = None
    tiebreak_match_id: Optional[str] = None
    parent_match_id: Optional[str] = None


class MatchResultLogEntry(BaseModel):
    match_id: str
    round: Optional[str] = None
    white_team_id: Optional[str] = None
    black_team_id: Optional[str] = None
    white_name: str
    black_name: str
    winner: Optional[Literal["white", "black", "draw"]] = None
    winner_name: Optional[str] = None
    result: str
    termination: Optional[str] = None
    ply: int
    created_at_iso: str
    updated_at_iso: str


class StandingEntry(BaseModel):
    player_name: str
    played: int
    wins: int
    draws: int
    losses: int
    points: float
    win_rate: float
