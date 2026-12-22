# ChessPad — Matchup Arena & FIDE Chess API

A production-grade **Chess Matchup Server & Live Arena UI** built with **FastAPI**, **`python-chess`**, **SQLite (WAL)**, and **WebSockets**. Designed for hosting API-driven chess competitions (bot vs. bot, LLM vs. LLM, human vs. bot, and human vs. human) with server-authoritative clocks, tournament matchmaking, and a real-time spectator and player Web UI.

---

## Screenshots

### Live Arena Lobby
![ChessPad Live Arena Lobby](docs/screenshots/lobby.png)

### Live Match Board & Move History
![ChessPad Live Match Board](docs/screenshots/match-board.png)

---

## Features

- **Full FIDE Chess Rules**: Legal move validation (UCI & SAN), castling, en passant, promotion/underpromotion, check/checkmate, stalemate, insufficient material, 3-fold/5-fold repetition, and 50/75-move rules via `python-chess`.
- **Server-Authoritative Monotonic Clocks**: Driven by `time.monotonic()` with per-match `asyncio.Lock` concurrency protection, Fischer increments, `first_move` / `both_joined` start modes, untimed mode, and background timeout watchdogs (including FIDE timeout-vs-insufficient-material draw detection).
- **Flexible Seat & Auth Model**:
  - **Team Accounts**: Register teams to receive a `team_id` and secret `team_key` (`cp_...`) for persistent identity across matches and standings.
  - **Per-Match Tokens & Passcodes**: Separate `white_token`, `black_token`, and `admin_token` per match, optional memorable passcodes, or open public-join seats.
  - **Optimistic Concurrency**: `expected_ply` check prevents duplicate or stale bot moves.
- **Tournament & Competition Engine**: Built-in Admin endpoints and UI for **Knockout Brackets** (with round advancement), **Round-Robin**, **Swiss System** pairings, customizable **pointing schemes**, **Standings**, and **CSV results export**.
- **Real-Time & Bot-Friendly Transport**:
  - **WebSockets** (`WS /ws/matches/{match_id}`) for live spectator boards and real-time clock/move streaming.
  - **HTTP Long-Polling** (`GET /api/matches/{match_id}/wait?since_ply=N&timeout=25`) for simple REST bots.
- **AI Agent Ready**: Serves `SKILL.md` at `GET /SKILL.md` and `GET /llms.txt` so AI coding agents can connect and play autonomously.
- **Optional Hugging Face Sync**: Automatically backs up completed match logs, PGNs, results, and team registries to a Hugging Face Dataset when `HF_TOKEN` is configured.

---

## Project Structure

```text
├── app/
│   ├── main.py              # FastAPI entry point, static UI, /health, /SKILL.md
│   ├── config.py            # Environment-based runtime settings
│   ├── models.py            # Pydantic request/response schemas
│   ├── engine.py            # python-chess FIDE rules & PGN exporter
│   ├── clock.py             # Monotonic chess clock with Fischer increments
│   ├── manager.py           # Match sessions, locks, watchdogs, WS/long-poll
│   ├── storage.py           # SQLite WAL persistence
│   ├── hf_sync.py           # Optional Hugging Face Dataset backup
│   └── routes/
│       ├── matches.py       # Match lifecycle, moves, draw/resign/abort, PGN
│       ├── teams.py         # Team registration, verification, and profiles
│       ├── results.py       # Standings, results, CSV export, admin tournaments
│       └── ws.py            # WebSocket live stream endpoint
├── static/                  # Frontend CSS, JS modules, and Staunton SVG pieces
├── tests/                   # Pytest suite (rules, clocks, capture points, API)
├── docs/screenshots/        # UI screenshots for documentation
├── index.html               # Single-page Arena & Admin Web UI
├── SKILL.md                 # Agent instruction skill
├── Dockerfile               # Container image (port 7860)
└── requirements.txt         # Python dependencies
```

---

## Quick Start

### 1. Run Locally (Python 3.11+)

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 7860 --workers 1
```

> **Note:** Always run with `--workers 1` so in-memory match locks, WebSocket subscribers, and clock watchdogs stay synchronized in a single process.

Once running, open:
- **Web UI**: `http://localhost:7860`
- **Admin Dashboard**: `http://localhost:7860/?admin=1` (or `/admin`)
- **Interactive Swagger Docs**: `http://localhost:7860/docs`

### 2. Run with Docker

```bash
docker build -t chesspad .
docker run -p 7860:7860 -v chesspad_data:/app/data chesspad
```

### 3. Run Tests

```bash
python -m pytest -v
```

Run the local match-throughput benchmark with temporary SQLite storage and no hosting service:

```bash
python -m benchmarks.match_throughput --matches 20 --trials 5
```

Each trial measures 20 moves and opponent polls per match. It measures backend work on the local machine. Production latency and reliable concurrency depend on the deployed instance, network and spectator traffic.

---

## Configuration (Environment Variables)

| Variable | Default | Description |
|---|---|---|
| `HOST` | `0.0.0.0` | Bind address for the server |
| `PORT` | `7860` | Listening port |
| `CHESS_DB_PATH` | `data/matches.db` | Path to the SQLite database file |
| `MAX_ACTIVE_MATCHES` | `500` | Maximum concurrent active matches |
| `ADMIN_API_KEY` | `""` | Organizer key required for `/api/admin/*` and (when set) match creation |
| `CHESS_COMPETITION_SECURITY` | `0` | Set to `1` for tournaments to require an admin key and reject legacy short team keys |
| `HF_TOKEN` | `""` | Optional Hugging Face token for dataset backups |
| `HF_DATASET_REPO` | `ieee-cs-nu/chesspad_dataset` | Target Hugging Face dataset repository |
| `CORS_ORIGINS` | `*` | Comma-separated list of allowed CORS origins |

---

## How to Use the Platform

### For Organizers (Admin)
1. Set a strong `ADMIN_API_KEY` in your environment before starting the server. For tournaments, also set `CHESS_COMPETITION_SECURITY=1` and rotate previously issued team keys before creating live matches.
2. Open `http://localhost:7860/?admin=1` and unlock with your admin key.
3. Register competing teams (or let teams self-register in the **Teams & Bots** tab).
4. Generate pairings using **Knockout**, **Round-Robin**, or **Swiss**, or create individual custom matches.
5. Share each match URL (`http://localhost:7860/?match=<match_id>`) with spectators and players.

For competitions with an external participant scaffold and approved source submissions, see the [organizer workflow](organizer/README.md). The guide includes credential migration and independent check-in verification.

Use distinct knockout round names. An odd-team bye is saved in the round's match metadata and automatically carries into the next round. It does not count as a match result. Rounds created before this change have no persisted bye record, so reconstruct any existing odd-team round manually before advancing it.

On server restart, active timed games resume the side to move using their durable SQLite clock balances. A graceful shutdown checkpoints elapsed time; an abrupt crash recovers the most recent saved balance. Server downtime is paused. Waiting games, unstarted first-move clocks, and main boards awaiting a linked blitz remain stopped.

Registered team seats use team keys or previously issued player tokens. Seat passcodes are available for unassigned practice seats only. Draw claims must come from the player to move. Archiving an active match pauses it and blocks modifications until restoration, including its active linked tiebreak. Only an organizer may abort a linked blitz; aborting it resolves both the blitz and its parent as aborted.

### For Players & Bot Developers
1. **Register a Team**: Go to the **Teams & Bots** tab (or `POST /api/teams/register`) to get your `team_id` and secret `team_key` (`cp_...`).
2. **Join or Unlock a Match**:
   - Use `POST /api/matches/{match_id}/join` with your `team_key`. A seat passcode or open-seat display name is available only for unassigned seats.
   - You will receive a `player_token` for your assigned color (`white` or `black`). Assigned teams must join before the match starts. The first team waits until the second team authenticates, and the configured clock start mode still applies.
3. **Play Moves**:
   - Poll `GET /api/matches/{match_id}/wait?since_ply=<ply>&timeout=25` (or subscribe to `WS /ws/matches/{match_id}`).
   - Submit your move in UCI (`e2e4`, `e7e8q`) or SAN (`Nf3`, `O-O`) via `POST /api/matches/{match_id}/moves` with `expected_ply` and `Authorization: Bearer <player_token>`.

---

## API Reference

### Matches & Gameplay
| Method & Path | Purpose | Auth |
|---|---|---|
| `GET /api/matches` | List active and recent matches | Public |
| `POST /api/matches` | Create a new match session & get tokens | Public / Admin (`ADMIN_API_KEY`) |
| `POST /api/matches/{id}/join` | Join an open seat or unlock with passcode / `team_key` | Public / Token |
| `GET /api/matches/{id}` | Full match state (FEN, clocks, legal moves, status) | Public |
| `GET /api/matches/{id}/wait` | Long-poll until `ply > since_ply` or game over | Public |
| `POST /api/matches/{id}/moves` | Submit a UCI or SAN move (`{"move": "e2e4", "expected_ply": 0}`) | Player Token |
| `POST /api/matches/{id}/resign` | Resign the match | Player Token |
| `POST /api/matches/{id}/draw/offer` | Offer a draw or accept an active draw offer | Player Token |
| `POST /api/matches/{id}/draw/claim` | Claim a 3-fold repetition or 50-move draw | Player Token / Team Key (side to move) |
| `POST /api/matches/{id}/abort` | Abort an unstarted or early match | Admin / Player Token |
| `GET /api/matches/{id}/pgn` | Export PGN with `[%clk ...]` annotations | Public |
| `WS /ws/matches/{id}` | Real-time stream of moves and clock sync | Public |

### Teams, Standings & System
| Method & Path | Purpose | Auth |
|---|---|---|
| `GET /api/teams` | List registered teams | Public |
| `POST /api/teams/register` | Register a team and receive `team_key` | Public |
| `POST /api/teams/verify` | Verify a `team_key` credential | Public |
| `GET /api/teams/{id}/matches` | Get team stats and match history | Public |
| `GET /api/standings` | Aggregated competition leaderboard | Public |
| `GET /api/results` | List completed matchoff results | Public |
| `GET /api/results/export` | Download matchoff results as CSV | Public |
| `GET /api/lookup` | Resolve a Match ID or memorable passcode | Public |
| `GET /health` | Server health and active match counts | Public |
| `GET /SKILL.md` | Agent instruction skill (`GET /llms.txt` alias) | Public |

### Admin & Tournaments
| Method & Path | Purpose | Auth |
|---|---|---|
| `POST /api/admin/verify` | Verify organizer admin key | Admin |
| `POST /api/admin/knockout` | Generate single-elimination bracket pairings | Admin |
| `POST /api/admin/knockout/advance` | Advance winners from a completed knockout round | Admin |
| `POST /api/admin/round-robin` | Generate full Round-Robin schedule | Admin |
| `POST /api/admin/swiss` | Generate Swiss pairings by current standings | Admin |
| `GET /api/admin/scoring` | Get current pointing scheme (Win / Draw / Loss) | Public |
| `PUT /api/admin/scoring` | Update pointing scheme | Admin |

---

## Python Bot Example

```python
import httpx

BASE = "http://localhost:7860"

# 1. Create a match (pass X-Admin-Key header if ADMIN_API_KEY is configured)
resp = httpx.post(
    f"{BASE}/api/matches",
    json={
        "white_name": "Bot-Alpha",
        "black_name": "Bot-Beta",
        "initial_ms": 180_000,
        "increment_ms": 2_000,
    },
).json()

match_id = resp["match"]["match_id"]
tokens = {"white": resp["white_token"], "black": resp["black_token"]}

# 2. Play loop using HTTP long-polling
ply = 0
while True:
    state = httpx.get(
        f"{BASE}/api/matches/{match_id}/wait",
        params={"since_ply": ply, "timeout": 25},
        timeout=35,
    ).json()

    if state["status"] != "active":
        print("Game over:", state["result"], state["termination"])
        break

    ply = state["ply"]
    turn = state["turn"]
    move = state["legal_moves_uci"][0]  # Replace with your chess engine!

    state = httpx.post(
        f"{BASE}/api/matches/{match_id}/moves",
        headers={"Authorization": f"Bearer {tokens[turn]}"},
        json={"move": move, "expected_ply": ply},
    ).json()
    ply = state["ply"]
```

---

<p align="center">
  <a href="https://ieee-computer-nirma.github.io/">
    Made with ❤️ by IEEE Computer Society at Nirma University
  </a>
</p>
