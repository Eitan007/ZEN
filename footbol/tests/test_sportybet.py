import json
import unittest

from footbol.sportybet import normalise_events, parse_html, parse_payload


class SportyBetAdapterTests(unittest.TestCase):
    def test_normalises_selected_markets(self):
        events = normalise_events([{
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "home_handicap_odds": "1.17",
            "home_win_odds": "1.40",
            "home_win_draw_odds": "1.12",
            "over_0_5_odds": 1.04,
        }])
        self.assertEqual(len(events), 1)
        markets = events[0]["bookmakers"][0]["markets"]
        self.assertEqual(
            {market["key"] for market in markets},
            {"home_handicap", "h2h", "double_chance", "totals"},
        )
        handicap = next(market for market in markets if market["key"] == "home_handicap")
        winner = next(market for market in markets if market["key"] == "h2h")
        double_chance = next(market for market in markets if market["key"] == "double_chance")
        totals = next(market for market in markets if market["key"] == "totals")
        self.assertEqual(handicap["outcomes"][0]["point"], 2.0)
        self.assertEqual(winner["outcomes"][0]["price"], 1.4)
        self.assertEqual(double_chance["outcomes"][0]["name"], "Home or Draw")
        self.assertEqual(totals["outcomes"][0]["point"], 0.5)

    def test_accepts_json_payload_and_explicit_html_export(self):
        payload = json.dumps({"events": [{
            "homeTeam": "Arsenal", "awayTeam": "Chelsea",
            "handicap_odds": 1.18, "over05Odds": 1.03,
        }]}).encode()
        self.assertEqual(len(parse_payload(payload)), 1)
        html = '<article data-home-team="Arsenal" data-away-team="Chelsea" data-home-win-odds="1.40" data-home-or-draw-odds="1.12" data-handicap-home-odds="1.18" data-over-0-5-odds="1.03"></article>'
        self.assertEqual(len(parse_html(html)), 1)
        html_markets = parse_html(html)[0]["bookmakers"][0]["markets"]
        self.assertEqual(
            {market["key"] for market in html_markets},
            {"h2h", "double_chance", "home_handicap", "totals"},
        )


if __name__ == "__main__":
    unittest.main()
