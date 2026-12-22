"""Local match-manager benchmark using temporary SQLite data. No live server calls."""
from __future__ import annotations

import argparse
import asyncio
import statistics
import tempfile
import time
from pathlib import Path

import chess

from app.hf_sync import HFDatasetSync
from app.manager import MatchManager
from app.models import CreateMatchRequest
from app.storage import MatchStorage


MOVES = (
    'e2e4', 'e7e5', 'g1f3', 'b8c6', 'f1c4', 'g8f6', 'd2d3', 'f8c5',
    'b1c3', 'd7d6', 'c1g5', 'c8g4', 'h2h3', 'g4h5', 'g2g4', 'h5g6',
    'f3h4', 'g6e4', 'd3e4', 'h7h6',
)


async def run(match_count: int) -> float:
    with tempfile.TemporaryDirectory() as directory:
        storage = MatchStorage(Path(directory) / 'benchmark.db')
        manager = MatchManager(storage=storage, hf_sync=HFDatasetSync(token="", repo_id=""))
        try:
            games = [await manager.create_match(CreateMatchRequest(
                white_name=f'White {index}', black_name=f'Black {index}', untimed=True,
            )) for index in range(match_count)]
            start = time.perf_counter()
            for ply, move in enumerate(MOVES):
                waiters = [asyncio.create_task(manager.wait_for_update(game.match.match_id, ply, 4))
                           for game in games]
                await asyncio.sleep(0)
                results = await asyncio.gather(*(manager.submit_move(
                    game.match.match_id, game.white_token if ply % 2 == 0 else game.black_token,
                    move, expected_ply=ply,
                ) for game in games))
                polled = await asyncio.gather(*waiters)
                if any(state.ply != ply + 1 for state in [*results, *polled]):
                    raise RuntimeError('A move or opponent poll observed the wrong ply')
            return time.perf_counter() - start
        finally:
            manager.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matches', type=int, default=20)
    parser.add_argument('--trials', type=int, default=5)
    args = parser.parse_args()
    if args.matches < 1 or args.trials < 1:
        parser.error('Match and trial counts must be positive')
    board = chess.Board()
    for move in MOVES:
        board.push_uci(move)
    times = [asyncio.run(run(args.matches)) for _ in range(args.trials)]
    operations = len(MOVES) * args.matches
    print(f'{args.matches} matches, {operations} moves and {operations} opponent polls per trial')
    print(f'Median {statistics.median(times):.3f}s; range {min(times):.3f}–{max(times):.3f}s ({args.trials} trials)')


if __name__ == '__main__':
    main()
