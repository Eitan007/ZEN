import json
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from footbol.backtest import build_historical_replay, export_historical_replay, seed_rollover_ledger
from footbol.historical_import import download_historical_results, import_historical_results


class _DownloadedFile(BytesIO):
    status = 200

    def geturl(self):
        return "https://provider.example/premier-league.csv"

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class HistoricalReplayTests(unittest.TestCase):
    def test_seed_copies_only_the_selected_mode_and_refuses_a_second_seed(self):
        payload = {
            "simulation": {
                "continuationMode": "balanced",
                "baseStake": 100,
                "startingReserve": 1000,
                "endingReserve": 900,
                "endingRollover": 144,
            },
            "historicalSlips": [
                {"id": "balanced-1", "date": "2025-08-01", "mode": "balanced", "status": "won"},
                {"id": "minimum-1", "date": "2025-08-01", "mode": "minimum", "status": "won"},
                {"id": "balanced-2", "date": "2025-08-02", "mode": "balanced", "status": "lost"},
            ],
        }
        with tempfile.TemporaryDirectory() as temporary:
            history = seed_rollover_ledger(payload, temporary)
            self.assertEqual([item["id"] for item in history["slips"]], ["balanced-1", "balanced-2"])
            self.assertTrue(all(item["historical"] for item in history["slips"]))
            self.assertEqual(history["balance"], 1044.0)
            self.assertEqual(payload["simulation"]["seededToLiveLedger"], True)
            with self.assertRaisesRegex(ValueError, "not empty"):
                seed_rollover_ledger(payload, temporary)

    def test_same_day_results_do_not_leak_and_three_nil_wins_over_half_goal(self):
        """A replay must not use one same-day result in another same-day pick."""

        source = {
            "season": "2025-26",
            "fixtures": [
                {
                    "id": "earlier",
                    "competition": "England - Premier League",
                    "date": "2025-08-01",
                    "home": "Alpha",
                    "away": "Bravo",
                    "homeGoals": 1,
                    "awayGoals": 0,
                },
                {
                    "id": "three-nil",
                    "competition": "England - Premier League",
                    "date": "2025-08-02",
                    "home": "Alpha",
                    "away": "Charlie",
                    "homeGoals": 3,
                    "awayGoals": 0,
                },
                {
                    "id": "same-day",
                    "competition": "England - Premier League",
                    "date": "2025-08-02",
                    "home": "Alpha",
                    "away": "Delta",
                    "homeGoals": 0,
                    "awayGoals": 0,
                },
            ],
        }

        with tempfile.TemporaryDirectory() as temporary:
            source_file = Path(temporary) / "completed.json"
            source_file.write_text(json.dumps(source), encoding="utf-8")
            # Any positive score should qualify.  This makes the test check
            # the time-ordering rule rather than the chosen public threshold.
            with patch.dict(os.environ, {"FOOTBOL_THRESHOLD": "0.1"}, clear=False):
                replay = build_historical_replay(source_file)

        predictions = {item["id"]: item for item in replay["predictions"]}
        self.assertEqual(
            predictions["three-nil-home-win"]["score"],
            predictions["same-day-home-win"]["score"],
        )
        self.assertEqual(
            predictions["three-nil-over-05-goals"]["score"],
            predictions["same-day-over-05-goals"]["score"],
        )
        self.assertTrue(predictions["three-nil-over-05-goals"]["won"])
        self.assertFalse(predictions["same-day-over-05-goals"]["won"])
        self.assertEqual(replay["goalsMarketLine"], 0.5)

        self.assertEqual(replay["version"], 4)
        self.assertTrue(replay["simulation"]["oddsIsSimulated"])
        self.assertEqual(replay["simulation"]["oddsSource"], "configured historical simulation")
        self.assertTrue(replay["historicalSlips"])
        self.assertIn("combinedOdds", replay["historicalSlips"][0])
        self.assertIn("balanceAfter", replay["historicalSlips"][0])
        self.assertTrue(replay["historicalSlips"][0]["oddsIsSimulated"])

    def test_importer_skips_incomplete_rows_and_export_writes_public_replay(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results"
            results.mkdir()
            (results / "premier-league.csv").write_text(
                "Date,HomeTeam,AwayTeam,FTHG,FTAG\n"
                "01/08/25,Alpha,Bravo,2,0\n"
                "02/08/2025,Charlie,Delta,,\n",
                encoding="utf-8",
            )
            manifest = root / "sources.json"
            manifest.write_text(
                json.dumps(
                    {
                        "season": "2025-26",
                        "provenance": {
                            "provider": "Test provider",
                            "licence": "Test licence",
                            "termsUrl": "https://provider.example/terms",
                        },
                        "sources": [
                            {
                                "competition": "England - Premier League",
                                "file": "results/premier-league.csv",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            completed = root / "completed.json"
            imported = import_historical_results(manifest, completed)

            self.assertEqual(imported["fixtures"], 1)
            self.assertEqual(imported["skippedIncomplete"], 1)
            clean_source = json.loads(completed.read_text(encoding="utf-8"))
            self.assertEqual(clean_source["fixtures"][0]["date"], "2025-08-01")
            self.assertEqual(clean_source["provenance"]["provider"], "Test provider")

            output = root / "public" / "backtest.json"
            replay = export_historical_replay(completed, output)
            self.assertTrue(output.is_file())
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), replay)
            self.assertEqual(replay["provenance"]["termsUrl"], "https://provider.example/terms")

    def test_importer_supports_brazil_columns_and_filters_source_season(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results"
            results.mkdir()
            (results / "brazil.csv").write_text(
                "Country,League,Season,Date,Home,Away,HG,AG\n"
                "Brazil,Serie A,2024,01/12/24,Old Home,Old Away,1,1\n"
                "Brazil,Serie A,2025,01/12/25,New Home,New Away,2,0\n",
                encoding="utf-8",
            )
            manifest = root / "sources.json"
            manifest.write_text(
                json.dumps({
                    "season": "2025-26",
                    "sources": [{
                        "competition": "Brazil - Serie A",
                        "file": "results/brazil.csv",
                        "rowSeason": "2025",
                    }],
                }),
                encoding="utf-8",
            )
            completed = root / "completed.json"
            imported = import_historical_results(manifest, completed)

            self.assertEqual(imported["fixtures"], 1)
            fixture = json.loads(completed.read_text(encoding="utf-8"))["fixtures"][0]
            self.assertEqual(fixture["date"], "2025-12-01")
            self.assertEqual(fixture["homeGoals"], 2)
            self.assertEqual(fixture["awayGoals"], 0)

    def test_default_export_also_updates_built_static_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_file = root / "completed.json"
            source_file.write_text(json.dumps({
                "fixtures": [{
                    "competition": "England - Premier League",
                    "date": "2025-08-01",
                    "home": "Alpha",
                    "away": "Bravo",
                    "homeGoals": 2,
                    "awayGoals": 0,
                }],
            }), encoding="utf-8")
            source_data = root / "web" / "public" / "data"
            built_data = root / "web" / "out" / "data"

            with patch.dict(os.environ, {
                "FOOTBOL_STATIC_DATA_DIR": str(source_data),
                "FOOTBOL_STATIC_OUTPUT_DATA_DIR": str(built_data),
                "FOOTBOL_BACKTEST_OUTPUT_FILE": "",
            }, clear=False):
                replay = export_historical_replay(source_file)

            for destination in (source_data, built_data):
                self.assertEqual(
                    json.loads((destination / "backtest.json").read_text(encoding="utf-8")),
                    replay,
                )

    def test_downloader_uses_manifest_url_and_keeps_files_inside_manifest_folder(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = root / "sources.json"
            manifest.write_text(
                json.dumps(
                    {
                        "season": "2025-26",
                        "sources": [
                            {
                                "competition": "England - Premier League",
                                "file": "results/premier-league.csv",
                                "url": "https://provider.example/premier-league.csv",
                            },
                            {
                                "competition": "England - Championship",
                                "file": "results/championship.csv",
                                "url": "",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with patch(
                "footbol.historical_import.urlopen",
                return_value=_DownloadedFile(b"Date,HomeTeam,AwayTeam,FTHG,FTAG\\n"),
            ) as request:
                result = download_historical_results(manifest)

            self.assertEqual(result["downloaded"], 1)
            self.assertEqual(result["skippedWithoutUrl"], 1)
            self.assertEqual(result["bytes"], 34)
            self.assertTrue((root / "results" / "premier-league.csv").is_file())
            self.assertEqual(request.call_count, 1)


if __name__ == "__main__":
    unittest.main()
