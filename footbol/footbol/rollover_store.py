"""Durable private ledger for the daily rollover record.

The public site only receives a static dashboard JSON file.  This SQLite file
stays on the job machine and holds the source of truth for reserve money,
active rollover money, frozen slips, and streaks.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


class RolloverStore:
    """Store the rollover ledger in SQLite and migrate the old JSON once."""

    def __init__(
        self,
        path: Path,
        legacy_path: Path,
        base_stake: float,
        starting_reserve: float,
    ) -> None:
        self.path = path
        self.legacy_path = legacy_path
        self.base_stake = base_stake
        self.starting_reserve = starting_reserve

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS rollover_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS rollover_slips (date TEXT PRIMARY KEY, payload TEXT NOT NULL)"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS rollover_streaks (id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
        )
        return connection

    def _normalise(self, source: dict[str, Any], slips: list[dict[str, Any]], streaks: list[dict[str, Any]]) -> dict[str, Any]:
        """Read older ledger shapes without inventing a second money balance."""
        base = float(source.get("baseStake", self.base_stake))
        starting = float(source.get("startingReserve", self.starting_reserve))
        if "reserveBalance" in source:
            reserve = float(source["reserveBalance"])
        elif slips:
            # Old ledgers had a single balance. Preserve it as reserve instead
            # of pretending an old open slip is an active rollover.
            reserve = float(source.get("balance", starting))
        else:
            reserve = starting
        active = float(source.get("activeRollover", 0.0))
        return {
            "baseStake": round(base, 2),
            "startingReserve": round(starting, 2),
            "reserveBalance": round(reserve, 2),
            "activeRollover": round(active, 2),
            "balance": round(reserve + active, 2),
            "nextStreakNumber": int(source.get("nextStreakNumber", 1)),
            "activeStreakId": source.get("activeStreakId") or None,
            "slips": slips,
            "streaks": streaks,
        }

    def load(self) -> dict[str, Any]:
        with self._connect() as connection:
            rows = connection.execute("SELECT key, value FROM rollover_meta").fetchall()
            slips = [json.loads(row[0]) for row in connection.execute("SELECT payload FROM rollover_slips ORDER BY date").fetchall()]
            streaks = [json.loads(row[0]) for row in connection.execute("SELECT payload FROM rollover_streaks ORDER BY id").fetchall()]
            if rows or slips:
                meta = {key: json.loads(value) for key, value in rows}
                return self._normalise(meta, slips, streaks)

        # A one-time migration keeps previous published records rather than
        # restarting a public track record.
        if self.legacy_path.exists():
            try:
                legacy = json.loads(self.legacy_path.read_text(encoding="utf-8"))
                if isinstance(legacy, dict):
                    history = self._normalise(
                        legacy,
                        [item for item in legacy.get("slips", []) if isinstance(item, dict)],
                        [item for item in legacy.get("streaks", []) if isinstance(item, dict)],
                    )
                    self.save(history)
                    return history
            except (json.JSONDecodeError, OSError, TypeError, ValueError):
                pass
        return self._normalise({}, [], [])

    def save(self, history: dict[str, Any]) -> None:
        history["balance"] = round(
            float(history.get("reserveBalance", 0.0)) + float(history.get("activeRollover", 0.0)), 2
        )
        with self._connect() as connection:
            for key in (
                "baseStake",
                "startingReserve",
                "reserveBalance",
                "activeRollover",
                "balance",
                "nextStreakNumber",
                "activeStreakId",
            ):
                connection.execute(
                    "INSERT INTO rollover_meta(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, json.dumps(history[key])),
                )
            for slip in history.get("slips", []):
                date = str(slip.get("date", ""))
                if date:
                    connection.execute(
                        "INSERT INTO rollover_slips(date, payload) VALUES(?, ?) "
                        "ON CONFLICT(date) DO UPDATE SET payload=excluded.payload",
                        (date, json.dumps(slip, separators=(",", ":"))),
                    )
            for streak in history.get("streaks", []):
                identifier = str(streak.get("id", ""))
                if identifier:
                    connection.execute(
                        "INSERT INTO rollover_streaks(id, payload) VALUES(?, ?) "
                        "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                        (identifier, json.dumps(streak, separators=(",", ":"))),
                    )
