import json
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from footbol.api_football_history import fetch_api_football_results
from footbol.cli import load_local_env


class _ApiResponse(BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class ApiFootballHistoryTests(unittest.TestCase):
    def test_cli_loads_env_from_repository_root_when_started_there(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / ".env").write_text(
                "FOOTBOL_TEST_ROOT_ENV=loaded-from-root\n",
                encoding="utf-8",
            )
            previous = os.environ.pop("FOOTBOL_TEST_ROOT_ENV", None)
            try:
                with patch("footbol.cli.Path.cwd", return_value=root):
                    load_local_env()
                self.assertEqual(os.environ.get("FOOTBOL_TEST_ROOT_ENV"), "loaded-from-root")
            finally:
                os.environ.pop("FOOTBOL_TEST_ROOT_ENV", None)
                if previous is not None:
                    os.environ["FOOTBOL_TEST_ROOT_ENV"] = previous

    def test_fetches_only_completed_rows_and_writes_compact_private_source_file(self):
        document = {
            "errors": {},
            "paging": {"current": 1, "total": 1},
            "response": [
                {
                    "fixture": {
                        "id": 77,
                        "date": "2025-08-10T14:00:00+00:00",
                        "status": {"short": "FT"},
                    },
                    "teams": {
                        "home": {"name": "Alpha"},
                        "away": {"name": "Bravo"},
                    },
                    "goals": {"home": 3, "away": 1},
                    "score": {"fulltime": {"home": 3, "away": 1}},
                },
                {
                    "fixture": {
                        "id": 78,
                        "date": "2025-08-11T14:00:00+00:00",
                        "status": {"short": "NS"},
                    },
                    "teams": {
                        "home": {"name": "Charlie"},
                        "away": {"name": "Delta"},
                    },
                    "goals": {"home": None, "away": None},
                },
            ],
        }
        config = {
            "competitions": {"supported": ["England - Premier League"]},
            "backtest": {
                "api_football": {
                    "base_url": "https://history.example",
                    "season": "2025",
                    "league_ids": {"England - Premier League": 39},
                }
            },
        }

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_file = root / "config.json"
            output_file = root / "private" / "completed.json"
            config_file.write_text(json.dumps(config), encoding="utf-8")
            with patch.dict(
                os.environ,
                {
                    "FOOTBOL_CONFIG_FILE": str(config_file),
                    "FOOTBOL_FOOTBALL_API_KEY": "not-a-real-key",
                },
                clear=False,
            ), patch(
                "footbol.api_football_history.urlopen",
                return_value=_ApiResponse(json.dumps(document).encode("utf-8")),
            ) as open_request:
                result = fetch_api_football_results(output_file)

            self.assertEqual(result, {"fixtures": 1, "skipped": 1, "requests": 1, "season": "2025"})
            saved = json.loads(output_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["fixtures"], [{
                "id": "api-football-77",
                "competition": "England - Premier League",
                "date": "2025-08-10",
                "home": "Alpha",
                "away": "Bravo",
                "homeGoals": 3,
                "awayGoals": 1,
            }])
            self.assertNotIn("not-a-real-key", output_file.read_text(encoding="utf-8"))
            request = open_request.call_args.args[0]
            self.assertIn("league=39", request.full_url)
            self.assertIn("season=2025", request.full_url)
            self.assertEqual(
                next(value for key, value in request.header_items() if key.casefold() == "x-apisports-key"),
                "not-a-real-key",
            )

    def test_requires_private_key_before_any_request(self):
        with patch.dict(os.environ, {"FOOTBOL_FOOTBALL_API_KEY": ""}, clear=False):
            with self.assertRaisesRegex(ValueError, "FOOTBOL_FOOTBALL_API_KEY"):
                fetch_api_football_results("unused.json")

    def test_accepts_earlier_api_football_key_name(self):
        document = {"errors": {}, "paging": {"current": 1, "total": 1}, "response": []}
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(
                os.environ,
                {
                    "FOOTBOL_FOOTBALL_API_KEY": "",
                    "FOOTBOL_API_FOOTBALL_KEY": "legacy-key",
                },
                clear=False,
            ), patch(
                "footbol.api_football_history._league_ids",
                return_value={"England - Premier League": 39},
            ), patch(
                "footbol.api_football_history._read_json", return_value=document
            ) as read_json:
                fetch_api_football_results(Path(temporary) / "completed.json")
            request = read_json.call_args.args[0]
            self.assertEqual(
                next(value for key, value in request.header_items() if key.casefold() == "x-apisports-key"),
                "legacy-key",
            )


if __name__ == "__main__":
    unittest.main()
