import json
import os
import re
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from scripts.accounts.auth import get_user, pass_psychology_test, register_user
from scripts.accounts.database import (
    approve_user,
    get_accounts_connection,
    mark_email_verified,
    update_user_profile,
)
from scripts.analysis.model_analysis import analyze_model, compute_brier_benchmark_suite
from scripts.analysis.sliding_window import (
    compute_historical_sliding_window_match_ratings,
    compute_sliding_window_leaderboard,
)
from scripts.glicko.glicko2 import DEFAULT_RD, DEFAULT_RATING, DEFAULT_SIGMA
from web.app import create_app


def _build_in_memory_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE matches (
            match_id TEXT PRIMARY KEY,
            date TEXT NOT NULL,
            pitch TEXT NOT NULL,
            players_a INTEGER,
            players_b INTEGER,
            goals_a INTEGER,
            goals_b INTEGER,
            is_tournament INTEGER DEFAULT 0
        );
        CREATE TABLE match_players (
            match_id TEXT NOT NULL,
            player_id INTEGER NOT NULL,
            team TEXT NOT NULL
        );
        CREATE TABLE match_ratings (
            match_id TEXT NOT NULL,
            player_id INTEGER NOT NULL,
            rating_type TEXT NOT NULL,
            rating REAL NOT NULL,
            rd REAL,
            sigma REAL
        );
        """
    )
    return conn


class SlidingWindowComputationTest(unittest.TestCase):
    def test_last_x_wdl_and_soft_reset_glicko(self):
        conn = _build_in_memory_db()
        players = {1: {}, 2: {}}

        # 20 BOX matches: first 5 lost by player 1, last 15 won by player 1.
        for idx in range(1, 21):
            mid = f"2026-01-{idx:02d}-1"
            goals_a, goals_b = (0, 3) if idx <= 5 else (3, 0)
            conn.execute(
                "INSERT INTO matches (match_id, date, pitch, players_a, players_b, goals_a, goals_b, is_tournament) VALUES (?, ?, 'box', 1, 1, ?, ?, 0)",
                (mid, f"2026-01-{idx:02d}", goals_a, goals_b),
            )
            conn.execute("INSERT INTO match_players VALUES (?, 1, 'a')", (mid,))
            conn.execute("INSERT INTO match_players VALUES (?, 2, 'b')", (mid,))
            # Store historical pre-window/after-match rating snapshots
            conn.execute(
                "INSERT INTO match_ratings VALUES (?, 1, 'total', ?, ?, ?)",
                (mid, 1400.0 if idx == 5 else 1500.0, 80.0, DEFAULT_SIGMA),
            )
            conn.execute(
                "INSERT INTO match_ratings VALUES (?, 2, 'total', ?, ?, ?)",
                (mid, 1500.0, 80.0, DEFAULT_SIGMA),
            )
            conn.execute(
                "INSERT INTO match_ratings VALUES (?, 1, 'box', ?, ?, ?)",
                (mid, 1400.0 if idx == 5 else 1500.0, 80.0, DEFAULT_SIGMA),
            )
            conn.execute(
                "INSERT INTO match_ratings VALUES (?, 2, 'box', ?, ?, ?)",
                (mid, 1500.0, 80.0, DEFAULT_SIGMA),
            )
        conn.commit()

        result = compute_sliding_window_leaderboard(conn, players)

        # Window 15: only the last 15 wins
        p1_w15 = result["15"][1]["total"]
        self.assertEqual(p1_w15["games"], 15)
        self.assertEqual(p1_w15["wins"], 15)
        self.assertEqual(p1_w15["losses"], 0)
        self.assertEqual(p1_w15["win_percent"], 100.0)
        self.assertIn("rating", p1_w15)
        self.assertIn("rd", p1_w15)
        self.assertIn("conservative", p1_w15)
        # 15 straight wins from soft-reset ~1467 should be well above 1500
        self.assertGreater(p1_w15["rating"], DEFAULT_RATING)

        # Window 25: all 20 matches (15 wins, 5 losses)
        p1_w25 = result["25"][1]["total"]
        self.assertEqual(p1_w25["games"], 20)
        self.assertEqual(p1_w25["wins"], 15)
        self.assertEqual(p1_w25["losses"], 5)
        self.assertEqual(p1_w25["win_percent"], 75.0)
        self.assertIn("rating", p1_w25)

        # Window 10 & 50: W/D/L only, no Glicko keys
        p1_w10 = result["10"][1]["total"]
        self.assertEqual(p1_w10["games"], 10)
        self.assertNotIn("rating", p1_w10)
        self.assertNotIn("rating", result["50"][1]["total"])

        # HF pitch has 0 games
        self.assertEqual(result["15"][1]["hf"]["games"], 0)

    def test_tournament_half_weight(self):
        conn = _build_in_memory_db()
        players = {1: {}, 2: {}}
        conn.execute(
            "INSERT INTO matches (match_id, date, pitch, players_a, players_b, goals_a, goals_b, is_tournament) VALUES ('2026-02-01-1', '2026-02-01', 'hf', 1, 1, 2, 1, 1)"
        )
        conn.execute("INSERT INTO match_players VALUES ('2026-02-01-1', 1, 'a')")
        conn.execute("INSERT INTO match_players VALUES ('2026-02-01-1', 2, 'b')")
        conn.commit()

        result = compute_sliding_window_leaderboard(conn, players)
        self.assertEqual(result["15"][1]["hf"]["games"], 0.5)
        self.assertEqual(result["15"][1]["hf"]["wins"], 0.5)
        self.assertEqual(result["15"][1]["hf"]["win_percent"], 100.0)

    def test_window_accumulates_15_effective_games_with_tournaments(self):
        conn = _build_in_memory_db()
        players = {1: {}, 2: {}}
        # 2 older losses (weight 1.0 each), then 13 normal wins (13.0) + 4 tournament wins (0.5 each = 2.0) = 17 rows, 15.0 effective wins
        for idx in range(1, 16):
            mid = f"2026-03-{idx:02d}-1"
            goals_a, goals_b = (0, 2) if idx <= 2 else (2, 0)
            conn.execute(
                "INSERT INTO matches (match_id, date, pitch, players_a, players_b, goals_a, goals_b, is_tournament) VALUES (?, ?, 'box', 1, 1, ?, ?, 0)",
                (mid, f"2026-03-{idx:02d}", goals_a, goals_b),
            )
            conn.execute("INSERT INTO match_players VALUES (?, 1, 'a')", (mid,))
            conn.execute("INSERT INTO match_players VALUES (?, 2, 'b')", (mid,))
        for t_idx in range(1, 5):
            mid = f"2026-03-20-{t_idx}"
            conn.execute(
                "INSERT INTO matches (match_id, date, pitch, players_a, players_b, goals_a, goals_b, is_tournament) VALUES (?, '2026-03-20', 'box', 1, 1, 2, 0, 1)",
                (mid,),
            )
            conn.execute("INSERT INTO match_players VALUES (?, 1, 'a')", (mid,))
            conn.execute("INSERT INTO match_players VALUES (?, 2, 'b')", (mid,))
        conn.commit()

        result = compute_sliding_window_leaderboard(conn, players)
        p1_w15 = result["15"][1]["total"]
        self.assertEqual(p1_w15["games"], 15)
        self.assertEqual(p1_w15["wins"], 15)
        self.assertEqual(p1_w15["losses"], 0)
        self.assertEqual(p1_w15["win_percent"], 100.0)

    def test_historical_sliding_window_match_ratings_and_analyze_model(self):
        conn = _build_in_memory_db()
        # 18 matches across 17 dates (2 matches on day 18 share pre-session rating)
        for idx in range(1, 19):
            date_str = f"2026-04-{min(idx, 17):02d}"
            mid = f"{date_str}-{1 if idx < 18 else 2}"
            conn.execute(
                "INSERT INTO matches (match_id, date, pitch, players_a, players_b, goals_a, goals_b, is_tournament) VALUES (?, ?, 'box', 1, 1, 2, 0, 0)",
                (mid, date_str),
            )
            conn.execute("INSERT INTO match_players VALUES (?, 1, 'a')", (mid,))
            conn.execute("INSERT INTO match_players VALUES (?, 2, 'b')", (mid,))
            for rt in ("total", "box"):
                conn.execute(
                    "INSERT INTO match_ratings VALUES (?, 1, ?, ?, 120.0, ?)",
                    (mid, rt, 1500.0 + idx * 5, DEFAULT_SIGMA),
                )
                conn.execute(
                    "INSERT INTO match_ratings VALUES (?, 2, ?, ?, 120.0, ?)",
                    (mid, rt, 1500.0 - idx * 5, DEFAULT_SIGMA),
                )
        conn.commit()

        hist_sw = compute_historical_sliding_window_match_ratings(conn, window=15)
        self.assertEqual(len(hist_sw), 18)
        # First match has no prior history -> DEFAULT_RATING
        self.assertEqual(hist_sw["2026-04-01-1"][1]["total"]["rating"], DEFAULT_RATING)
        # Same-day matches on 2026-04-17 share identical pre-session rating
        self.assertEqual(
            hist_sw["2026-04-17-1"][1]["total"]["rating"],
            hist_sw["2026-04-17-2"][1]["total"]["rating"],
        )
        # After 16 wins, pre-match rating before day 17 is well above DEFAULT_RATING
        self.assertGreater(hist_sw["2026-04-17-1"][1]["total"]["rating"], DEFAULT_RATING)

        analysis = analyze_model(conn, mode="total", match_ratings_override=hist_sw)
        # Match 1 has both players at DEFAULT_RATING (exact 50/50 -> excluded from macro favorite view)
        self.assertEqual(analysis["games"], 17)
        self.assertEqual(analysis["excluded"], 1)


class SlidingWindowRouteTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_accounts_db = Path(self.temp_dir.name) / "test_accounts.db"
        os.environ["RB48_ACCOUNTS_DATABASE_FILE"] = str(self.test_accounts_db)

        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self):
        os.environ.pop("RB48_ACCOUNTS_DATABASE_FILE", None)
        self.temp_dir.cleanup()

    def _create_user(self, psychology_passed=False, opt_out=0):
        unique_name = f"sw_usr_{int(time.time() * 1000000)}"
        email = f"{unique_name}@example.com"
        user_id, _ = register_user(unique_name, email, "password123", role="user")
        conn = get_accounts_connection()
        try:
            mark_email_verified(conn, user_id)
            approve_user(conn, user_id, approved=True)
            if opt_out:
                update_user_profile(conn, user_id, glicko_opt_out=1)
        finally:
            conn.close()
        if psychology_passed:
            pass_psychology_test(user_id)
        return get_user(user_id)

    def _extract_window_select_html(self, html: str) -> str:
        m = re.search(r'<select id="window-filter"[^>]*>(.*?)</select>', html, re.S)
        self.assertIsNotNone(m, "#window-filter select should be rendered on /stats")
        return m.group(1)

    def _extract_sliding_windows_json(self, html: str) -> dict:
        m = re.search(r"window\.statsSlidingWindows\s*=\s*(\{.*?\});", html, re.S)
        self.assertIsNotNone(m, "window.statsSlidingWindows JSON should be present on /stats")
        return json.loads(m.group(1))

    def test_non_glicko_user_defaults_to_15_and_hides_ratings(self):
        user = self._create_user(psychology_passed=False)
        with self.client.session_transaction() as sess:
            sess["user_id"] = user["id"]

        resp = self.client.get("/stats")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        select_html = self._extract_window_select_html(html)
        self.assertIn('<option value="15" selected>', select_html)
        self.assertIn('<option value="10">', select_html)
        self.assertIn('<option value="25">', select_html)
        self.assertIn('<option value="50">', select_html)
        self.assertIn('<option value="all">', select_html)

        sw = self._extract_sliding_windows_json(html)
        for pid_map in sw.get("15", {}).values():
            for pitch_data in pid_map.values():
                self.assertNotIn("rating", pitch_data)
                self.assertNotIn("rd", pitch_data)
                self.assertNotIn("conservative", pitch_data)

    def test_glicko_user_defaults_to_all_with_25_and_15_options(self):
        user = self._create_user(psychology_passed=True, opt_out=0)
        with self.client.session_transaction() as sess:
            sess["user_id"] = user["id"]

        resp = self.client.get("/stats")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        select_html = self._extract_window_select_html(html)
        self.assertIn('<option value="all" selected>', select_html)
        self.assertIn('<option value="25">', select_html)
        self.assertIn('<option value="15">', select_html)
        self.assertNotIn('value="10"', select_html)
        self.assertNotIn('value="50"', select_html)

    def test_glicko_opt_out_user_gets_non_glicko_window_selector(self):
        user = self._create_user(psychology_passed=True, opt_out=1)
        with self.client.session_transaction() as sess:
            sess["user_id"] = user["id"]

        resp = self.client.get("/stats")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        select_html = self._extract_window_select_html(html)
        self.assertIn('<option value="15" selected>', select_html)
        sw = self._extract_sliding_windows_json(html)
        for pid_map in sw.get("15", {}).values():
            for pitch_data in pid_map.values():
                self.assertNotIn("rating", pitch_data)

    def test_model_analysis_form_switcher_routes(self):
        user = self._create_user(psychology_passed=True, opt_out=0)
        with self.client.session_transaction() as sess:
            sess["user_id"] = user["id"]

        resp15 = self.client.get("/model-analysis?model=form15")
        self.assertEqual(resp15.status_code, 200)
        html15 = resp15.get_data(as_text=True)
        self.assertIn("Form 15", html15)
        self.assertIn("Form 25", html15)
        self.assertIn("15", html15)

        resp25 = self.client.get("/model-analysis?tab=population&model=form25")
        self.assertEqual(resp25.status_code, 200)
        html25 = resp25.get_data(as_text=True)
        self.assertIn("model=form25", html25)
        self.assertIn("Brier Score", html15)
        self.assertIn("/brier-explainer", html15)

        resp_brier = self.client.get("/brier-explainer")
        self.assertEqual(resp_brier.status_code, 200)
        html_brier = resp_brier.get_data(as_text=True)
        self.assertIn("Glicko-2 (Standard)", html_brier)
        self.assertIn("50/50", html_brier)
        self.assertIn("75/25", html_brier)


if __name__ == "__main__":
    unittest.main()
