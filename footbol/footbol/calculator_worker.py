"""Worker 2: compute metrics and write CSV rows."""

from __future__ import annotations

import sys
from queue import Empty, Queue

from footbol.csv_store import upsert_analysis_row
from footbol.metrics import analyze_fixture


def run_calculator_worker(
    queue: Queue, csv_path: str, *, done_sentinel: object
) -> None:
    while True:
        try:
            item = queue.get(timeout=0.5)
        except Empty:
            continue
        if item is done_sentinel:
            break
        fixture = item
        try:
            row = analyze_fixture(fixture)
            upsert_analysis_row(csv_path, row)
            print(
                f"[calculator] {row.home} vs {row.away} "
                f"-> GOAL%={row.goal_percent} WIN%={row.win_percent}",
                file=sys.stderr,
            )
        except Exception as exc:
            print(
                f"[calculator] failed {fixture.home_name} vs "
                f"{fixture.away_name}: {exc}",
                file=sys.stderr,
            )
