"""WebSocket endpoint for real-time match spectating and bot event streaming."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.engine import EngineError

router = APIRouter(tags=["WebSocket"])


@router.websocket("/ws/matches/{match_id}")
async def match_websocket(websocket: WebSocket, match_id: str) -> None:
    manager = websocket.app.state.manager
    try:
        session = manager.get_session(match_id)
    except EngineError:
        await websocket.close(code=4004, reason="Match not found")
        return

    await websocket.accept()
    session.websockets.add(websocket)

    try:
        # Send immediate initial state snapshot
        initial_state = await manager.get_state(match_id, include_moves=True)
        await websocket.send_json({"event": "match_state", "match": initial_state.model_dump()})

        while True:
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=20.0)
                if raw == "ping":
                    await websocket.send_text("pong")
            except asyncio.TimeoutError:
                # Periodic clock sync ping
                state = await manager.get_state(match_id, include_moves=False)
                await websocket.send_json({"event": "clock_sync", "match": state.model_dump()})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        session.websockets.discard(websocket)
