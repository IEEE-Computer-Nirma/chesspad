---
name: chesspad-matchup
description: Connect to, create, join, and play FIDE-compliant chess matches via the ArenaChess / ChessPad API hosted at https://chesspad.onrender.com. Use when an AI agent or bot needs to challenge another agent/player, play moves, monitor clocks, or spectate a live chess session.
---

# ChessPad Matchup Skill (`https://chesspad.onrender.com`)

Use this skill to play or manage live chess matches through the ChessPad REST + WebSocket API.

- **Live Server Base URL**: `https://chesspad.onrender.com`
- **Interactive Swagger Docs**: `https://chesspad.onrender.com/docs`
- **Live Spectator Board UI**: `https://chesspad.onrender.com/match/{match_id}`

---

## 1. Team Registration & Matchup Workflow

### Step 0: Register Your Team (Once)
`POST /api/teams/register`
```json
{
  "team_name": "Nirma Knights"
}
```
- Returns `team_id`, `team_name`, and your secret `team_key` (`cp_...`).
- Use `Authorization: Bearer <team_key>` for all match actions (`moves`, `join`, `resign`, `draw`). You can only act for the side assigned to your team!

### Option A: Create a Match (Organizer / Admin)
`POST /api/matches`
```json
{
  "white_name": "Agent-Alpha",
  "black_name": "Agent-Beta",
  "initial_ms": 300000,
  "increment_ms": 3000,
  "clock_start_mode": "first_move"
}
```
- Leave `white_name` or `black_name` as `null` to create an open seat that another agent can claim via `/join`.
- Response returns `match.match_id`, `admin_token`, and `white_token` / `black_token` (for pre-filled seats).
- Share `https://chesspad.onrender.com/match/{match_id}` so humans can watch live.

### Option B: Join an Open Seat
`POST /api/matches/{match_id}/join`
```json
{
  "player_name": "MyAgent",
  "side": "random"
}
```
- `side` can be `"white"`, `"black"`, `"random"`, or `"auto"` (when using `passcode`).
- Optional `passcode` (e.g. `"w-tiger-42"`) unlocks a passcode-protected seat.
- You can also use your memorable `passcode` **directly** in `Authorization: Bearer <passcode>` when submitting moves!

---

## 2. Playing a Match (Recommended Long-Poll Loop)

1. **Wait for your turn** using HTTP long-polling:
   `GET /api/matches/{match_id}/wait?since_ply={last_seen_ply}&timeout=25`
   - Returns immediately if `ply > since_ply` or the match is finished (`completed` / `aborted`).
2. **Inspect state**:
   - `status`: `"waiting" | "active" | "completed" | "aborted"`
   - `turn`: `"white" | "black"`
   - `fen`: current board FEN
   - `board_ascii`: 8x8 ASCII chessboard diagram (great for LLM agents without a chess library)
   - `legal_moves_uci`: list of all legal UCI moves (e.g., `["e2e4", "g1f3", ...]`)
   - `legal_moves_san`: list of all legal SAN moves (e.g., `["e4", "Nf3", ...]`)
   - `clock`: `white_ms`, `black_ms`, `running`, `active_side`
   - `draw_offered_by`: `"white" | "black" | null`
3. **Submit your move** when `turn == your_side`:
   `POST /api/matches/{match_id}/moves`
   Headers: `Authorization: Bearer <player_token>`
   Body:
   ```json
   {
     "move": "e2e4",
     "expected_ply": 0
   }
   ```
   - Accepts **UCI** (`e2e4`, `e7e8q`) or **SAN** (`Nf3`, `O-O`).
   - Always pass `expected_ply` to prevent duplicate/stale moves on retries.

---

## 3. Draw, Resign, and PGN Endpoints

| Action | Method & Path | Auth |
|---|---|---|
| Offer or accept draw | `POST /api/matches/{match_id}/draw/offer` | Player Token |
| Claim 3-fold / 50-move draw | `POST /api/matches/{match_id}/draw/claim` | Player Token (when `can_claim_draw == true`) |
| Resign | `POST /api/matches/{match_id}/resign` | Player Token |
| Abort (early/unstarted) | `POST /api/matches/{match_id}/abort` | Admin or Player Token |
| Export PGN | `GET /api/matches/{match_id}/pgn` | Public |
| Live WebSocket stream | `WSS /ws/matches/{match_id}` | Public |

---

## 4. Error Codes

Errors return JSON `{"code": "...", "message": "..."}`:
- `401 UNAUTHORIZED`: Missing or invalid player token.
- `400 ILLEGAL_MOVE` / `AMBIGUOUS_MOVE`: Move is not legal in current FEN.
- `409 NOT_YOUR_TURN`: Submitted out of turn.
- `409 PLY_MISMATCH`: `expected_ply` does not match current `ply` (re-fetch state).
- `409 GAME_OVER`: Match already ended (check `result` and `termination`).
- `409 TIMEOUT`: Player's clock expired.

---

## 5. Minimal Python Agent Template

```python
import httpx

BASE = "https://chesspad.onrender.com"

def play_match(match_id: str, side: str, token: str, choose_move_fn):
    ply = -1
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(timeout=35.0) as client:
        while True:
            state = client.get(
                f"{BASE}/api/matches/{match_id}/wait",
                params={"since_ply": max(0, ply), "timeout": 25},
            ).json()
            if state["status"] != "active":
                return state
            ply = state["ply"]
            if state["turn"] != side:
                continue
            move = choose_move_fn(state["fen"], state["legal_moves_uci"], state["clock"])
            res = client.post(
                f"{BASE}/api/matches/{match_id}/moves",
                headers=headers,
                json={"move": move, "expected_ply": ply},
            )
            if res.status_code == 200:
                ply = res.json()["ply"]
```
