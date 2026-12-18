import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from footbol.constants import CSV_HEADER
from footbol.models import FixtureStatus, ScrapedFixture
from footbol.state_store import save_fixture_cache
from footbol.web_export import (
    _choose_slip_options,
    _candidate_combinations,
    _qualifying_predictions,
    _slip_candidate_pool,
    _live_odds_index,
    check_odds_connection,
    export_web_data,
    publish_static_data,
    refresh_static_site_settings,
    write_static_site_data,
)


class WebExportTests(unittest.TestCase):
    def make_fixture(self, home, away, score="", day="2026/11/23"):
        return ScrapedFixture(
            fixture_url=f"https://example.test/{day}/{home}-{away}",
            match_day=day,
            home_team_url="",
            away_team_url="",
            home_name=home,
            away_name=away,
            comp="England - Premier League",
            status=FixtureStatus.FINISHED if score else FixtureStatus.SCHEDULED,
            final_score=score,
        )

    def write_analysis(self, path):
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_HEADER.split(","))
            writer.writeheader()
            writer.writerows(
                [
                    {"HOME": "Alpha FC", "AWAY": "Bravo FC", "COMP": "England - Premier League", "WIN_PERCENT": 92, "GOAL_PERCENT": 91},
                    {"HOME": "City FC", "AWAY": "Delta FC", "COMP": "England - Premier League", "WIN_PERCENT": 90, "GOAL_PERCENT": 89},
                ]
            )

    def test_freezes_provider_odds_and_settles_markets(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data_dir = root / "data"
            analysis = root / "analysis.csv"
            output = root / "dashboard.json"
            odds_file = root / "odds.json"
            self.write_analysis(analysis)
            save_fixture_cache(str(data_dir), self.make_fixture("Alpha FC", "Bravo FC"))
            save_fixture_cache(str(data_dir), self.make_fixture("City FC", "Delta FC"))
            odds_file.write_text(json.dumps([
                {"sport_key": "soccer_epl", "home_team": "Alpha FC", "away_team": "Bravo FC", "commence_time": "2026-11-23T12:00:00Z", "bookmakers": [{"title": "Provider A", "markets": [{"key": "h2h", "outcomes": [{"name": "Alpha FC", "price": 1.22}]}, {"key": "totals", "outcomes": [{"name": "Over", "point": 2.5, "price": 1.09}]}]}]},
                {"sport_key": "soccer_epl", "home_team": "City FC", "away_team": "Delta FC", "commence_time": "2026-11-23T13:00:00Z", "bookmakers": [{"title": "Provider A", "markets": [{"key": "h2h", "outcomes": [{"name": "City FC", "price": 1.21}]}, {"key": "totals", "outcomes": [{"name": "Over", "point": 2.5, "price": 1.08}]}]}]},
            ]), encoding="utf-8")

            with patch.dict(os.environ, {"FOOTBOL_ODDS_FILE": str(odds_file), "FOOTBOL_ODDS_PROVIDER": "Provider A"}, clear=False):
                first = export_web_data(str(analysis), str(data_dir), str(output))
                slip = first["currentSlip"]
                self.assertEqual(first["odds"]["status"], "live")
                # Each qualifying market is a separate prediction card. Both
                # fixtures qualify for Home Win and Over 2.5 Goals here.
                self.assertEqual(len(first["predictions"]), 4)
                self.assertEqual(
                    {prediction["market"] for prediction in first["predictions"]},
                    {"HOME_WIN", "OVER_GOALS"},
                )
                goal_picks = [pick for pick in first["predictions"] if pick["market"] == "OVER_GOALS"]
                self.assertTrue(all(pick["marketLine"] == 2.5 for pick in goal_picks))
                self.assertTrue(all(prediction["score"] >= 80 for prediction in first["predictions"]))
                self.assertTrue(all(prediction["time"] for prediction in first["predictions"]))
                self.assertEqual(set(slip["options"]), {"minimum", "maximum", "balanced"})
                self.assertLessEqual(slip["options"]["maximum"]["combinedOdds"], 4.0)
                self.assertEqual(slip["options"]["maximum"]["rules"]["maximumCombinedOdds"], 4.0)
                self.assertTrue(all(selection["oddsProvider"] == "Provider A" for selection in slip["selections"]))
                self.assertEqual(len({selection["fixtureId"] for selection in slip["selections"]}), len(slip["selections"]))

                save_fixture_cache(str(data_dir), self.make_fixture("Alpha FC", "Bravo FC", "3-0"))
                save_fixture_cache(str(data_dir), self.make_fixture("City FC", "Delta FC", "2-1"))
                second = export_web_data(str(analysis), str(data_dir), str(output))

            settled = second["currentSlip"]
            self.assertEqual(settled["status"], "won")
            self.assertEqual(settled["activeRolloverAfter"], settled["potentialPayout"])
            self.assertEqual(
                settled["balanceAfter"],
                settled["reserveBalanceAfter"] + settled["potentialPayout"],
            )
            self.assertEqual(settled["reserveBalanceAfter"], first["startingReserve"] - first["baseStake"])
            self.assertTrue((data_dir / "rollover.sqlite3").exists())

    def test_loss_ends_streak_and_next_day_uses_a_new_base_stake(self):
        """A losing slip must not carry losing money into a new rollover."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data_dir = root / "data"
            analysis = root / "analysis.csv"
            output = root / "dashboard.json"
            odds_file = root / "odds.json"
            self.write_analysis(analysis)
            odds_file.write_text(json.dumps([
                {"sport_key": "soccer_epl", "home_team": "Alpha FC", "away_team": "Bravo FC", "commence_time": "2026-11-23T12:00:00Z", "bookmakers": [{"title": "Provider A", "markets": [{"key": "h2h", "outcomes": [{"name": "Alpha FC", "price": 1.22}]}, {"key": "totals", "outcomes": [{"name": "Over", "point": 2.5, "price": 1.09}]}]}]},
                {"sport_key": "soccer_epl", "home_team": "City FC", "away_team": "Delta FC", "commence_time": "2026-11-23T13:00:00Z", "bookmakers": [{"title": "Provider A", "markets": [{"key": "h2h", "outcomes": [{"name": "City FC", "price": 1.21}]}, {"key": "totals", "outcomes": [{"name": "Over", "point": 2.5, "price": 1.08}]}]}]},
            ]), encoding="utf-8")
            save_fixture_cache(str(data_dir), self.make_fixture("Alpha FC", "Bravo FC"))
            save_fixture_cache(str(data_dir), self.make_fixture("City FC", "Delta FC"))

            with patch.dict(os.environ, {
                "FOOTBOL_ODDS_FILE": str(odds_file),
                "FOOTBOL_ODDS_PROVIDER": "Provider A",
            }, clear=False):
                first = export_web_data(str(analysis), str(data_dir), str(output), "2026/11/23")
                first_slip = first["currentSlip"]

                # 0-0 loses both possible markets: Home Win and Over 2.5.
                save_fixture_cache(str(data_dir), self.make_fixture("Alpha FC", "Bravo FC", "0-0"))
                save_fixture_cache(str(data_dir), self.make_fixture("City FC", "Delta FC", "0-0"))
                save_fixture_cache(str(data_dir), self.make_fixture("Alpha FC", "Bravo FC", day="2026/11/24"))
                save_fixture_cache(str(data_dir), self.make_fixture("City FC", "Delta FC", day="2026/11/24"))
                next_day = export_web_data(str(analysis), str(data_dir), str(output), "2026/11/24")

            lost = next(slip for slip in next_day["history"] if slip["date"] == "2026/11/23")
            replacement = next_day["currentSlip"]
            self.assertEqual(lost["status"], "lost")
            self.assertEqual(lost["activeRolloverAfter"], 0.0)
            self.assertEqual(lost["balanceAfter"], first["startingReserve"] - first["baseStake"])
            self.assertEqual(replacement["stakeSource"], "reserve")
            self.assertEqual(replacement["stake"], first["baseStake"])
            self.assertNotEqual(replacement["streakId"], first_slip["streakId"])
            self.assertEqual(next_day["reserveBalance"], first["startingReserve"] - (2 * first["baseStake"]))
            self.assertEqual(next_day["activeRollover"], first["baseStake"])
            ended = next(streak for streak in next_day["streaks"] if streak["id"] == first_slip["streakId"])
            self.assertEqual(ended["status"], "ended")
            self.assertEqual(ended["length"], 1)

    def test_higher_return_mode_stays_under_the_odds_cap(self):
        predictions = [
            {
                "id": f"fixture-{index}-home-win",
                "fixtureId": f"fixture-{index}",
                "odds": 1.6,
                "score": 90,
            }
            for index in range(4)
        ]

        with patch.dict(os.environ, {"FOOTBOL_MAXIMUM_COMBINED_ODDS": "4"}, clear=False):
            options = _choose_slip_options("2026/11/23", predictions, 100)

        self.assertEqual(options["maximum"]["combinedOdds"], 2.56)
        self.assertLessEqual(options["maximum"]["combinedOdds"], 4.0)

    def test_board_keeps_all_qualifying_predictions_but_slips_use_top_twenty(self):
        fixtures = [
            {
                "id": f"fixture-{index}",
                "home": f"Home {index}",
                "away": f"Away {index}",
                "competition": "England - Premier League",
                "country": "England",
                "division": "Premier League",
                "date": "2026/11/23",
                "time": "12:00",
                "oddsProvider": "Provider A",
                "winPercent": 100 - index / 10,
                "goalPercent": 0,
                "homeWinOdds": 1.2,
                "goalsOdds": None,
            }
            for index in range(21)
        ]

        predictions = _qualifying_predictions(fixtures)

        self.assertEqual(len(predictions), 21)
        self.assertEqual(len(_slip_candidate_pool(predictions)), 20)

    def test_home_result_markets_are_independent_but_exclusive_in_a_slip(self):
        fixture = {
            "id": "fixture-1",
            "home": "Alpha FC",
            "away": "Bravo FC",
            "competition": "England - Premier League",
            "country": "England",
            "division": "Premier League",
            "date": "2026/11/23",
            "time": "12:00",
            "oddsProvider": "SportyBet",
            "winPercent": 88,
            "goalPercent": 0,
            "homeHandicapOdds": 1.10,
            "homeWinOdds": 1.40,
            "homeWinDrawOdds": 1.12,
            "goalsOdds": None,
        }
        predictions = _qualifying_predictions([fixture])
        self.assertEqual(
            {prediction["market"] for prediction in predictions},
            {"HOME_HANDICAP", "HOME_WIN", "HOME_WIN_DRAW"},
        )
        candidates = _candidate_combinations("2026/11/23", predictions)
        self.assertTrue(candidates)
        self.assertTrue(all(len(candidate["selections"]) == 1 for candidate in candidates))

    def test_prefers_one_bookmaker_with_both_required_markets(self):
        events = [{
            "sport_key": "soccer_epl",
            "home_team": "Alpha FC",
            "away_team": "Bravo FC",
            "commence_time": "2026-11-23T12:00:00Z",
            "bookmakers": [
                {
                    "title": "Partial provider",
                    "markets": [{"key": "h2h", "outcomes": [{"name": "Alpha FC", "price": 1.2}]}],
                },
                {
                    "title": "Complete provider",
                    "markets": [
                        {"key": "h2h", "outcomes": [{"name": "Alpha FC", "price": 1.3}]},
                        {"key": "totals", "outcomes": [{"name": "Over", "point": 2.5, "price": 1.1}]},
                    ],
                },
            ],
        }]
        with patch("footbol.web_export._load_odds_events", return_value=(events, {"provider": "The Odds API"})):
            quotes, _ = _live_odds_index()

        quote = quotes[("alphafc", "bravofc")]
        self.assertEqual(quote["provider"], "Complete provider")
        self.assertEqual(quote["homeWinOdds"], 1.3)
        self.assertEqual(quote["goalsOdds"], 1.1)

    def test_publishes_only_static_data_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data_dir = root / "private-data"
            analysis = root / "analysis.csv"
            public_data = root / "public-data"
            odds_file = root / "odds.json"
            self.write_analysis(analysis)
            save_fixture_cache(str(data_dir), self.make_fixture("Alpha FC", "Bravo FC"))
            save_fixture_cache(str(data_dir), self.make_fixture("City FC", "Delta FC"))
            odds_file.write_text(json.dumps([
                {"sport_key": "soccer_epl", "home_team": "Alpha FC", "away_team": "Bravo FC", "commence_time": "2026-11-23T12:00:00Z", "bookmakers": [{"title": "Provider A", "markets": [{"key": "h2h", "outcomes": [{"name": "Alpha FC", "price": 1.22}]}, {"key": "totals", "outcomes": [{"name": "Over", "point": 2.5, "price": 1.09}]}]}]},
                {"sport_key": "soccer_epl", "home_team": "City FC", "away_team": "Delta FC", "commence_time": "2026-11-23T13:00:00Z", "bookmakers": [{"title": "Provider A", "markets": [{"key": "h2h", "outcomes": [{"name": "City FC", "price": 1.21}]}, {"key": "totals", "outcomes": [{"name": "Over", "point": 2.5, "price": 1.08}]}]}]},
            ]), encoding="utf-8")

            with patch.dict(os.environ, {
                "FOOTBOL_ODDS_FILE": str(odds_file),
                "FOOTBOL_ODDS_PROVIDER": "Provider A",
                "FOOTBOL_ODDS_API_KEY": "private-key",
                "FOOTBOL_CONTACT_EMAIL": "hello@example.test",
                "FOOTBOL_DONATIONS_ENABLED": "true",
                "FOOTBOL_DONATION_URL": "https://donate.example.test",
                "FOOTBOL_DONATION_BANK": "Example Bank",
                "FOOTBOL_DONATION_ACCOUNT": "0000000000",
                "FOOTBOL_DONATION_HOLDER": "Example Holder",
            }, clear=False):
                result = publish_static_data(str(analysis), str(data_dir), str(public_data))

            dashboard = json.loads((public_data / "dashboard.json").read_text(encoding="utf-8"))
            settings = json.loads((public_data / "site.json").read_text(encoding="utf-8"))
            self.assertEqual(dashboard, result)
            self.assertNotIn("private-key", (public_data / "dashboard.json").read_text(encoding="utf-8"))
            self.assertEqual(settings, {
                "contactEmail": "hello@example.test",
                "donationsEnabled": True,
                "donationUrl": "https://donate.example.test",
                "donation": {
                    "bankName": "Example Bank",
                    "accountNumber": "0000000000",
                    "accountHolder": "Example Holder",
                },
            })

    def test_public_json_replacement_leaves_no_partial_or_shared_temp_file(self):
        """A publish must replace a complete document, even beside old data."""
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            target = destination / "dashboard.json"
            target.write_text('{"old": true}\n', encoding="utf-8")

            write_static_site_data({"safe": True}, str(destination))

            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"safe": True})
            self.assertFalse(list(destination.glob(".dashboard.json.*.tmp")))

    def test_default_publish_also_updates_the_built_static_copy(self):
        """A daily update must not require another Next.js build."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_data = root / "web" / "public" / "data"
            built_data = root / "web" / "out" / "data"
            with patch.dict(os.environ, {
                "FOOTBOL_STATIC_DATA_DIR": str(source_data),
                "FOOTBOL_STATIC_OUTPUT_DATA_DIR": str(built_data),
            }, clear=False):
                write_static_site_data({"safe": True})

            for destination in (source_data, built_data):
                self.assertEqual(
                    json.loads((destination / "dashboard.json").read_text(encoding="utf-8")),
                    {"safe": True},
                )
                self.assertTrue((destination / "site.json").is_file())

    def test_odds_connection_check_does_not_disclose_the_key(self):
        response = MagicMock()
        response.read.return_value = b"[]"
        response.headers.get.return_value = "499"
        connection = MagicMock()
        connection.__enter__.return_value = response

        with patch.dict(os.environ, {
            "FOOTBOL_ODDS_API_KEY": "private-key",
            "FOOTBOL_ODDS_API_BASE": "https://odds.example.test/v4",
        }, clear=False), patch("footbol.web_export.urlopen", return_value=connection):
            self.assertEqual(
                check_odds_connection(), {"sports": 0, "creditsRemaining": 499}
            )

    def test_donation_details_stay_private_until_explicitly_enabled(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            with patch.dict(os.environ, {
                "FOOTBOL_DONATIONS_ENABLED": "false",
                "FOOTBOL_DONATION_URL": "https://donate.example.test",
                "FOOTBOL_DONATION_BANK": "Private Bank",
                "FOOTBOL_DONATION_ACCOUNT": "0000000000",
                "FOOTBOL_DONATION_HOLDER": "Private Holder",
            }, clear=False):
                write_static_site_data({"safe": True}, str(destination))

            settings = json.loads((destination / "site.json").read_text(encoding="utf-8"))
            self.assertEqual(settings["donationsEnabled"], False)
            self.assertEqual(settings["donationUrl"], "")
            self.assertEqual(settings["donation"], {
                "bankName": "", "accountNumber": "", "accountHolder": "",
            })

    def test_shared_config_cannot_publish_contact_or_donation_details(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "config.json"
            destination = root / "public"
            config.write_text(json.dumps({
                "site": {
                    "contact_email": "should-not-publish@example.test",
                    "donations_enabled": True,
                    "donation_url": "https://should-not-publish.example.test",
                    "donation": {
                        "bank_name": "Should Not Publish",
                        "account_number": "0000000000",
                        "account_holder": "Should Not Publish",
                    },
                }
            }), encoding="utf-8")
            with patch.dict(os.environ, {
                "FOOTBOL_CONFIG_FILE": str(config),
                "FOOTBOL_CONTACT_EMAIL": "",
                "FOOTBOL_DONATIONS_ENABLED": "",
                "FOOTBOL_DONATION_URL": "",
                "FOOTBOL_DONATION_BANK": "",
                "FOOTBOL_DONATION_ACCOUNT": "",
                "FOOTBOL_DONATION_HOLDER": "",
            }, clear=False):
                write_static_site_data({"safe": True}, str(destination))

            settings = json.loads((destination / "site.json").read_text(encoding="utf-8"))
            self.assertEqual(settings, {
                "contactEmail": "",
                "donationsEnabled": False,
                "donationUrl": "",
                "donation": {
                    "bankName": "", "accountNumber": "", "accountHolder": "",
                },
            })

    def test_refreshing_public_settings_does_not_change_dashboard(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            dashboard_path = destination / "dashboard.json"
            dashboard_path.write_text('{"existing": true}\n', encoding="utf-8")
            with patch.dict(os.environ, {
                "FOOTBOL_CONTACT_EMAIL": "hello@example.test",
                "FOOTBOL_DONATIONS_ENABLED": "false",
            }, clear=False):
                refresh_static_site_settings(str(destination))

            self.assertEqual(
                dashboard_path.read_text(encoding="utf-8"), '{"existing": true}\n'
            )
            settings = json.loads((destination / "site.json").read_text(encoding="utf-8"))
            self.assertEqual(settings["contactEmail"], "hello@example.test")
            self.assertFalse(settings["donationsEnabled"])

        with patch.dict(os.environ, {"FOOTBOL_ODDS_API_KEY": "private-key"}, clear=False), patch(
            "footbol.web_export.urlopen", side_effect=RuntimeError("apiKey=private-key")
        ):
            with self.assertRaises(RuntimeError) as caught:
                check_odds_connection()
        self.assertEqual(
            str(caught.exception), "The Odds API connection could not be checked"
        )


if __name__ == "__main__":
    unittest.main()
