"""CLI entry points for footbol."""

from __future__ import annotations

import sys
import threading
import os
from datetime import datetime
from pathlib import Path
from queue import Queue

from footbol.calculator_worker import run_calculator_worker
from footbol.api_football_history import fetch_api_football_results
from footbol.backtest import export_historical_replay, seed_rollover_ledger
from footbol.historical_import import download_historical_results, import_historical_results
from footbol.config import string as config_string
from footbol.constants import DEFAULT_DATA_DIR
from footbol.models import GlobalState
from footbol.scraper_worker import run_scraper_worker
from footbol.state_store import load_global_state, save_global_state
from footbol.updater_worker import run_update_pass, run_updater_daemon
from footbol.vercel_sync import sync_public_data
from footbol.web_export import (
    check_configured_odds_source,
    export_web_data,
    initialize_static_site_data,
    publish_static_data,
    refresh_static_site_settings,
)

_DONE = object()


def load_local_env() -> None:
    """Load local job settings without replacing real environment variables."""
    # Accept both common launch locations: the package folder and the
    # repository root.  The first existing file wins.  Never replace values
    # supplied by the scheduler or shell.
    candidates = (Path.cwd() / ".env", Path(__file__).resolve().parents[1] / ".env")
    env_file = next((path for path in candidates if path.is_file()), None)
    if env_file is None:
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip()


def normalize_match_day(value: str) -> str:
    return value.replace("-", "/")


def parse_match_day(value: str):
    """Return a calendar day only for a valid job date."""

    try:
        return datetime.strptime(normalize_match_day(value), "%Y/%m/%d").date()
    except ValueError:
        return None


def csv_filename(match_day: str) -> str:
    return "Match Analysis " + match_day.replace("/", "-") + ".csv"


def skipped_daily_job_days(last_successful_date: str, match_day: str) -> int | None:
    """Return missed calendar days, or None when there is no usable date."""

    if not last_successful_date:
        return None
    try:
        previous = datetime.strptime(
            last_successful_date.replace("/", "-"), "%Y-%m-%d"
        ).date()
        target = datetime.strptime(
            match_day.replace("/", "-"), "%Y-%m-%d"
        ).date()
    except ValueError:
        return None
    difference = (target - previous).days
    if difference < 0:
        return None
    return max(difference - 1, 0)


def run_scrape(
    argv: list[str], *, refresh_team_histories: bool = True
) -> int:
    if len(argv) < 2:
        print(
            "Usage: footbol scrape <YYYY/MM/DD> [output.csv] [data_dir]",
            file=sys.stderr,
        )
        return 1

    match_day = normalize_match_day(argv[1])
    csv_path = argv[2] if len(argv) > 2 else csv_filename(match_day)
    data_dir = argv[3] if len(argv) > 3 else DEFAULT_DATA_DIR

    # Keep the last-update timestamp.  The updater uses it to report a
    # catch-up, and match_day prevents an old CSV from being published as new.
    state = load_global_state(data_dir)
    state.csv_path = csv_path
    state.match_day = match_day
    save_global_state(data_dir, state)

    queue: Queue = Queue()
    scrape_summary: dict[str, int | bool] = {}
    scraper = threading.Thread(
        target=run_scraper_worker,
        args=(queue, match_day, data_dir),
        kwargs={
            "done_sentinel": _DONE,
            "refresh_team_histories": refresh_team_histories,
            "result": scrape_summary,
        },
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

    if scrape_summary.get("fatal"):
        print("Scrape failed before the fixture list was read.", file=sys.stderr)
        return 1
    attempted = int(scrape_summary.get("attempted", 0))
    outside_scope = int(scrape_summary.get("skipped_outside_scope", 0))
    queued = int(scrape_summary.get("queued", 0))
    if attempted > outside_scope and queued == 0:
        print(
            "Scrape could not prepare any fixtures. The existing public data was kept.",
            file=sys.stderr,
        )
        return 1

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
    summary = run_update_pass(data_dir, csv_path)
    if summary["failed"]:
        print(
            "Update pass did not finish. The daily publish was not changed.",
            file=sys.stderr,
        )
        return 1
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


def run_export_web(argv: list[str]) -> int:
    data_dir = argv[1] if len(argv) > 1 else DEFAULT_DATA_DIR
    state = load_global_state(data_dir)
    csv_path = argv[2] if len(argv) > 2 else (state.csv_path or "Match Analysis.csv")
    output_path = argv[3] if len(argv) > 3 else "web/local/dashboard.json"
    payload = export_web_data(csv_path, data_dir, output_path, state.match_day or None)
    print(
        f"Web data exported: {len(payload['predictions'])} qualifying matches -> {output_path}"
    )
    return 0


def run_publish_static(argv: list[str]) -> int:
    data_dir = argv[1] if len(argv) > 1 else DEFAULT_DATA_DIR
    state = load_global_state(data_dir)
    csv_path = argv[2] if len(argv) > 2 else (state.csv_path or "Match Analysis.csv")
    output_dir = argv[3] if len(argv) > 3 else None
    payload = publish_static_data(csv_path, data_dir, output_dir, state.match_day or None)
    destination = output_dir or "the configured static site data folders"
    print(
        f"Static site data updated: {len(payload['predictions'])} qualifying predictions -> {destination}"
    )
    return 0


def run_initialize_static(argv: list[str]) -> int:
    output_dir = argv[1] if len(argv) > 1 else None
    initialize_static_site_data(output_dir)
    destination = output_dir or "the configured static site data folders"
    print(f"Initial public site data created -> {destination}")
    return 0


def run_publish_site_settings(argv: list[str]) -> int:
    """Publish contact/support settings without rebuilding the dashboard."""
    output_dir = argv[1] if len(argv) > 1 else None
    refresh_static_site_settings(output_dir)
    destination = output_dir or config_string(
        "FOOTBOL_STATIC_DATA_DIR", "publish.static_data_dir", "web/public/data"
    )
    print(f"Public site settings updated -> {destination}")
    return 0


def run_odds_status(argv: list[str]) -> int:
    """Test the configured private odds source without exposing credentials."""

    del argv
    try:
        status = check_configured_odds_source()
    except ValueError:
        print(
            "Live odds are not configured. Add the selected provider URL or file to .env.",
            file=sys.stderr,
        )
        return 1
    except RuntimeError:
        print(
            "The live odds source failed. Check its URL/file and internet connection.",
            file=sys.stderr,
        )
        return 1

    print(f"Odds source works: {status.get('provider', 'configured source')}.")
    print(f"Events read: {status.get('events', 0)}.")
    if status.get("source"):
        print(f"Source: {status['source']}.")
    return 0


def run_daily_static(argv: list[str]) -> int:
    arguments = [argument for argument in argv[1:] if argument != "--force"]
    force_refresh = "--force" in argv[1:]
    if not arguments:
        print(
            "Usage: footbol daily-static <YYYY/MM/DD> [data_dir] [csv] [site_data_dir] [--force]",
            file=sys.stderr,
        )
        return 1
    match_day = normalize_match_day(arguments[0])
    requested_day = parse_match_day(match_day)
    if requested_day is None:
        print(
            "[daily] match day must use a real YYYY/MM/DD date.",
            file=sys.stderr,
        )
        return 1
    data_dir = arguments[1] if len(arguments) > 1 else DEFAULT_DATA_DIR
    csv_path = arguments[2] if len(arguments) > 2 else csv_filename(match_day)
    output_dir = arguments[3] if len(arguments) > 3 else None
    state = load_global_state(data_dir)
    previous_day = parse_match_day(state.last_successful_daily_job_date)
    if previous_day is not None and requested_day < previous_day:
        print(
            "[daily] refusing an older match day than the last successful job. "
            "Use the historical record command for past data.",
            file=sys.stderr,
        )
        return 1
    if state.last_successful_daily_job_date == match_day and not force_refresh:
        print(
            f"[daily] {match_day} already completed; no second scrape was run.",
            file=sys.stderr,
        )
        return 0
    skipped_days = skipped_daily_job_days(
        state.last_successful_daily_job_date, match_day
    )
    if force_refresh:
        print(
            "[daily] forced refresh requested; rebuilding team form and replacing "
            "today's public board.",
            file=sys.stderr,
        )
    elif skipped_days:
        print(
            f"[daily] {skipped_days} daily job day(s) were missed; "
            "running a full fresh refresh.",
            file=sys.stderr,
        )
    elif not state.last_successful_daily_job_date:
        print("[daily] first completed daily job; running a full fresh refresh.", file=sys.stderr)
    else:
        print(
            "[daily] previous successful job was yesterday; using saved team form "
            "when the fixture source confirms the same competition.",
            file=sys.stderr,
        )
    # Results must be settled before today becomes the active match day.  The
    # scraper then rebuilds today's source snapshots and the calculator makes
    # a new board from them.
    if run_update(["update", data_dir]):
        return 1
    full_team_refresh = force_refresh or skipped_days is None or skipped_days > 0
    if run_scrape(
        ["scrape", match_day, csv_path, data_dir],
        refresh_team_histories=full_team_refresh,
    ):
        return 1
    args = ["publish-static", data_dir, csv_path]
    if output_dir:
        args.append(output_dir)
    result = run_publish_static(args)
    if result:
        return result

    # Optional remote publish. The local files are still the source of truth.
    # When the endpoint is configured, fail the job if Vercel did not receive
    # the new files. This makes a scheduler alert instead of silently serving
    # yesterday's board.
    try:
        sync_result = sync_public_data(output_dir)
    except (ValueError, RuntimeError) as error:
        print(f"[daily] Vercel publish failed: {error}", file=sys.stderr)
        return 1
    if sync_result.get("enabled"):
        print(
            f"[daily] Vercel data updated: {', '.join(sync_result['files'])}",
            file=sys.stderr,
        )

    # Do not write this at job start. A failed scrape or publish must leave
    # the old date in place so the next start recognises the missed day.
    state = load_global_state(data_dir)
    state.last_successful_daily_job_date = match_day
    save_global_state(data_dir, state)
    print(f"[daily] completed {match_day}", file=sys.stderr)
    return 0


def run_sync_vercel(argv: list[str]) -> int:
    """Upload already-published local JSON without running the daily job."""

    data_dir = argv[1] if len(argv) > 1 else None
    try:
        result = sync_public_data(data_dir)
    except (ValueError, RuntimeError) as error:
        print(f"Vercel publish failed: {error}", file=sys.stderr)
        return 1
    if not result.get("enabled"):
        print("Vercel sync is not configured. Set FOOTBOL_VERCEL_SYNC_URL.", file=sys.stderr)
        return 1
    print(f"Vercel data updated: {', '.join(result['files'])}")
    return 0


def run_backtest(argv: list[str]) -> int:
    seed_ledger = "--seed-ledger" in argv[1:]
    arguments = [item for item in argv[1:] if item != "--seed-ledger"]
    source_path = (
        arguments[0]
        if arguments
        else config_string("FOOTBOL_BACKTEST_SOURCE_FILE", "backtest.source_file", "")
    )
    if not source_path:
        print(
            "Usage: footbol backtest <completed-fixtures.json> [output.json] [--seed-ledger]",
            file=sys.stderr,
        )
        return 1
    output_path = arguments[1] if len(arguments) > 1 else None
    try:
        payload = export_historical_replay(source_path, output_path)
        if seed_ledger:
            seed_rollover_ledger(payload, os.getenv("FOOTBOL_DATA_DIR", "data"))
    except ValueError as error:
        print(f"Historical record failed: {error}", file=sys.stderr)
        return 1
    destination = output_path or config_string(
        "FOOTBOL_BACKTEST_OUTPUT_FILE",
        "backtest.output_file",
        "",
    ) or "the public and built static data folders"
    print(
        f"Historical record exported: {payload['totalPredictions']} predictions, "
        f"{payload['hitRate']}% correct -> {destination}"
    )
    if seed_ledger:
        print("Historical record seeded into the live rollover ledger.")
    return 0


def run_import_results(argv: list[str]) -> int:
    if len(argv) < 3:
        print(
            "Usage: footbol import-results <sources.json> <completed-fixtures.json>",
            file=sys.stderr,
        )
        return 1
    try:
        result = import_historical_results(argv[1], argv[2])
    except ValueError as error:
        print(f"Historical result import failed: {error}", file=sys.stderr)
        return 1
    print(
        f"Historical results imported: {result['fixtures']} completed fixtures from "
        f"{result['sourceFiles']} source file(s); {result['skippedIncomplete']} incomplete "
        f"row(s) skipped -> {argv[2]}"
    )
    return 0


def run_download_results(argv: list[str]) -> int:
    if len(argv) < 2:
        print("Usage: footbol download-results <sources.json>", file=sys.stderr)
        return 1
    try:
        result = download_historical_results(argv[1])
    except ValueError as error:
        print(f"Historical result download failed: {error}", file=sys.stderr)
        return 1
    print(
        f"Historical result download complete: {result['downloaded']} file(s), "
        f"{result['bytes']} bytes; {result['skippedWithoutUrl']} source(s) without a URL"
    )
    return 0


def run_fetch_api_football_results(argv: list[str]) -> int:
    """Create a private completed-fixtures file from API-Football."""

    output_path = (
        argv[1]
        if len(argv) > 1
        else config_string(
            "FOOTBOL_BACKTEST_SOURCE_FILE",
            "backtest.source_file",
            "private-data/api-football-2025-completed-fixtures.json",
        )
    )
    season = argv[2] if len(argv) > 2 else None
    try:
        result = fetch_api_football_results(output_path, season=season)
    except (ValueError, RuntimeError) as error:
        print(f"API-Football historical import failed: {error}", file=sys.stderr)
        return 1
    print(
        f"API-Football imported {result['fixtures']} completed fixtures "
        f"for {result['season']} in {result['requests']} request(s); "
        f"{result['skipped']} incomplete row(s) skipped -> {output_path}"
    )
    return 0


def print_usage() -> None:
    print(
        "Usage:\n"
        "  footbol scrape <YYYY/MM/DD> [csv] [data_dir]  — first-time fetch + cache\n"
        "  footbol update [data_dir] [csv]               — one incremental refresh\n"
        "  footbol daemon [data_dir] [csv]               — update every 5 hours\n"
        "  footbol export-web [data_dir] [csv] [json]     — create one dashboard JSON file\n"
        "  footbol publish-static [data_dir] [csv] [dir]  — create public static data files\n"
        "  footbol initialize-static [dir]                — create honest first-run public data\n"
        "  footbol publish-site-settings [dir]           — update public contact/support settings only\n"
        "  footbol odds-status                            — test the private live-odds connection\n"
        "  footbol daily-static <YYYY/MM/DD> [data_dir] [csv] [dir] [--force]\n"
        "                                               — scrape, calculate, and publish static data\n"
        "  footbol sync-vercel [data_dir]                 — upload existing public JSON to Vercel\n"
        "  footbol backtest <completed-fixtures.json> [output.json]\n"
        "                                               — create result-only historical record data\n"
        "  footbol import-results <sources.json> <completed-fixtures.json>\n"
        "                                               — convert completed result CSV files for replay\n"
        "  footbol download-results <sources.json>       — download authorised historical result CSV files\n"
        "  footbol fetch-api-football-results [completed-fixtures.json] [season]\n"
        "                                               — import private API-Football completed results",
        file=sys.stderr,
    )


def main(argv: list[str] | None = None) -> int:
    load_local_env()
    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        print_usage()
        return 1

    command = argv[0]
    rest = argv[1:]

    if command == "scrape":
        return run_scrape(argv)
    if command == "update":
        return run_update(argv)
    if command == "daemon":
        return run_daemon(argv)
    if command == "export-web":
        return run_export_web(argv)
    if command == "publish-static":
        return run_publish_static(argv)
    if command == "initialize-static":
        return run_initialize_static(argv)
    if command == "publish-site-settings":
        return run_publish_site_settings(argv)
    if command == "odds-status":
        return run_odds_status(argv)
    if command == "daily-static":
        return run_daily_static(argv)
    if command == "sync-vercel":
        return run_sync_vercel(argv)
    if command == "backtest":
        return run_backtest(argv)
    if command == "import-results":
        return run_import_results(argv)
    if command == "download-results":
        return run_download_results(argv)
    if command == "fetch-api-football-results":
        return run_fetch_api_football_results(argv)

    print_usage()
    return 1
