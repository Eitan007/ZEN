"""CLI entry points for footbol."""

from __future__ import annotations

import sys
import threading
from queue import Queue

from footbol.calculator_worker import run_calculator_worker
from footbol.constants import DEFAULT_DATA_DIR
from footbol.models import GlobalState
from footbol.scraper_worker import run_scraper_worker
from footbol.state_store import load_global_state, save_global_state
from footbol.updater_worker import run_update_pass, run_updater_daemon

_DONE = object()


def normalize_match_day(value: str) -> str:
    return value.replace("-", "/")


def csv_filename(match_day: str) -> str:
    return "Match Analysis " + match_day.replace("/", "-") + ".csv"


def run_scrape(argv: list[str]) -> int:
    if len(argv) < 2:
        print(
            "Usage: footbol scrape <YYYY/MM/DD> [output.csv] [data_dir]",
            file=sys.stderr,
        )
        return 1

    match_day = normalize_match_day(argv[1])
    csv_path = argv[2] if len(argv) > 2 else csv_filename(match_day)
    data_dir = argv[3] if len(argv) > 3 else DEFAULT_DATA_DIR

    state = GlobalState(csv_path=csv_path)
    save_global_state(data_dir, state)

    queue: Queue = Queue()
    scraper = threading.Thread(
        target=run_scraper_worker,
        args=(queue, match_day, data_dir),
        kwargs={"done_sentinel": _DONE},
    )
    calculator = threading.Thread(
        target=run_calculator_worker,
        args=(queue, csv_path),
        kwargs={"done_sentinel": _DONE},
    )
    scraper.start()
    calculator.start()
    scraper.join()
    calculator.join()

    print(f"Scrape done. Cache in {data_dir}/cache, CSV at {csv_path}")
    return 0


def run_update(argv: list[str]) -> int:
    data_dir = argv[1] if len(argv) > 1 else DEFAULT_DATA_DIR
    state = load_global_state(data_dir)
    csv_path = (
        argv[2]
        if len(argv) > 2
        else (state.csv_path or "Match Analysis.csv")
    )
    run_update_pass(data_dir, csv_path)
    print(f"Update pass done. CSV: {csv_path}")
    return 0


def run_daemon(argv: list[str]) -> int:
    data_dir = argv[1] if len(argv) > 1 else DEFAULT_DATA_DIR
    state = load_global_state(data_dir)
    csv_path = (
        argv[2]
        if len(argv) > 2
        else (state.csv_path or "Match Analysis.csv")
    )
    run_updater_daemon(data_dir, csv_path)
    return 0


def print_usage() -> None:
    print(
        "Usage:\n"
        "  footbol scrape <YYYY/MM/DD> [csv] [data_dir]  — first-time fetch + cache\n"
        "  footbol update [data_dir] [csv]               — one incremental refresh\n"
        "  footbol daemon [data_dir] [csv]               — update every 5 hours",
        file=sys.stderr,
    )


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        print_usage()
        return 1

    command = argv[0]
    rest = argv[1:]

    if command == "scrape":
        return run_scrape(rest)
    if command == "update":
        return run_update(rest)
    if command == "daemon":
        return run_daemon(rest)

    print_usage()
    return 1
