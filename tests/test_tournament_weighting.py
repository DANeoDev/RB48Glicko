from datetime import datetime, timedelta
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from scripts.accounts.auth import register_user
from scripts.accounts.database import (
    approve_user,
    get_accounts_connection,
    mark_email_verified,
    update_user_role,
)
from scripts.analysis.achievements import get_player_achievements
from scripts.analysis.streaks import get_dashboard_streaks
from scripts.analysis.tournaments import compute_tournament_standings_by_date
from scripts.database.database import (
    create_calibrations_table,
    create_match_players_table,
    create_match_ratings_table,
    create_matches_table,
    create_player_calibrated_priors_table,
    create_player_discovery_ratings_table,
    create_players_table,
    create_positions_table,
    create_ratings_table,
    create_aliases_table,
    get_connection,
)
from scripts.database.db_matches import get_player_stats
from scripts.database.db_players import add_alias
from scripts.database.db_ratings import get_ratings
from scripts.glicko.glicko2 import TOTAL
from scripts.matches.match_entry import add_match, process_new_matches
from web.app import app


class TournamentWeightingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_accounts_db = Path(self.temp_dir.name) / "test_accounts.db"
        self.test_rb48_db = Path(self.temp_dir.name) / "test_rb48.db"
        self.test_planner_db = Path(self.temp_dir.name) / "test_planner.db"

        self._prev_env = {
            k: os.environ.get(k)
            for k in ("RB48_ACCOUNTS_DATABASE_FILE", "RB48_DATABASE_FILE", "RB48_PLANNER_DATABASE_FILE")
        }
        os.environ["RB48_ACCOUNTS_DATABASE_FILE"] = str(self.test_accounts_db)
        os.environ["RB48_DATABASE_FILE"] = str(self.test_rb48_db)
        os.environ["RB48_PLANNER_DATABASE_FILE"] = str(self.test_planner_db)

        conn = get_connection()
        try:
            create_players_table(conn)
            create_aliases_table(conn)
            create_positions_table(conn)
            create_matches_table(conn)
            create_match_players_table(conn)
            create_ratings_table(conn)
            create_match_ratings_table(conn)
            create_calibrations_table(conn)
            create_player_calibrated_priors_table(conn)
            create_player_discovery_ratings_table(conn)
            for pid in range(1, 7):
                conn.execute("INSERT INTO players (player_id) VALUES (?)", (pid,))
                add_alias(conn, f"Player{pid}", pid, is_primary=True)
            conn.commit()
        finally:
            conn.close()

        self.admin_id, _ = register_user("t_admin", "t_admin@example.com", "pw123456", role="admin")
        acc_conn = get_accounts_connection()
        try:
            mark_email_verified(acc_conn, self.admin_id)
            approve_user(acc_conn, self.admin_id, True)
            update_user_role(acc_conn, self.admin_id, "admin")
        finally:
            acc_conn.close()

        app.config["TESTING"] = True
        self.app = app

    def tearDown(self):
        for k, v in self._prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.temp_dir.cleanup()

    def test_half_weight_stats_and_glicko_delta(self):
        conn = get_connection()
        try:
            # 2 tournament wins + 2 tournament losses for Player 1 vs 2 normal wins + 2 normal losses
            # Compare single tournament match delta vs single normal match delta
            add_match(conn, "2026-12-01", "hf", [1], [2], 3, 1, is_tournament=True)
            add_match(conn, "2026-12-02", "hf", [3], [4], 3, 1, is_tournament=False)
            process_new_matches(conn)

            stats = get_player_stats(conn)
            self.assertEqual(stats[1][TOTAL]["games"], 0.5)
            self.assertEqual(stats[1][TOTAL]["wins"], 0.5)
            self.assertEqual(stats[3][TOTAL]["games"], 1)
            self.assertEqual(stats[3][TOTAL]["wins"], 1)

            ratings = get_ratings(conn)
            delta_tourn = ratings[1][TOTAL]["rating"] - 1500.0
            delta_norm = ratings[3][TOTAL]["rating"] - 1500.0
            # Half weight produces smaller rating delta and higher remaining RD
            self.assertGreater(delta_tourn, 0.0)
            self.assertLess(delta_tourn, delta_norm)
            self.assertGreater(ratings[1][TOTAL]["rd"], ratings[3][TOTAL]["rd"])
        finally:
            conn.close()

    def test_tournament_standings_and_placement_streaks_and_matches_modal(self):
        conn = get_connection()
        try:
            # Day 1: Normal win for Team A [1, 2]
            add_match(conn, "2026-12-01", "hf", [1, 2], [3, 4], 2, 0, is_tournament=False)
            # Day 2: 3-team tournament:
            # Team A [1, 2]: beats C 3-0, draws B 1-1 => 4 pts, +3 GD => 1st place (WIN)
            # Team B [3, 4]: beats C 2-1, draws A 1-1 => 4 pts, +1 GD => 2nd place (DRAW)
            # Team C [5, 6]: loses both => 0 pts => 3rd place (LOSS)
            add_match(conn, "2026-12-02", "hf", [1, 2], [5, 6], 3, 0, is_tournament=True)
            add_match(conn, "2026-12-02", "hf", [3, 4], [5, 6], 2, 1, is_tournament=True)
            add_match(conn, "2026-12-02", "hf", [1, 2], [3, 4], 1, 1, is_tournament=True)
            # Day 3: Normal win for Team A [1, 2] and Team B [3, 4] vs [5, 6]
            add_match(conn, "2026-12-03", "hf", [1, 2], [5, 6], 2, 0, is_tournament=False)
            add_match(conn, "2026-12-03", "hf", [3, 4], [5, 6], 2, 0, is_tournament=False)
            process_new_matches(conn)

            # Player 1: Win (Day1) -> 1st/Win (Day2) -> Win (Day3) => 3-game winning streak
            ach1 = {a["id"]: a for a in get_player_achievements(conn, 1)}
            self.assertIn("3", ach1["winning_streak_total"]["progress_text"])

            # Player 3: Loss (Day1) -> 2nd/Draw (Day2) -> Win (Day3) => unbeaten streak = 2, win streak = 1
            ach3 = {a["id"]: a for a in get_player_achievements(conn, 3)}
            self.assertIn("2", ach3["unbeaten_streak_total"]["progress_text"])
            self.assertIn("1", ach3["winning_streak_total"]["progress_text"])

            dash = get_dashboard_streaks(conn)
            win_map = {s["player_id"]: s["count"] for s in dash["by_pitch"]["total"]["active_win_streaks"]}
            unb_map = {s["player_id"]: s["count"] for s in dash["by_pitch"]["total"]["active_unbeaten_streaks"]}
            self.assertEqual(win_map.get(1), 3)
            self.assertEqual(unb_map.get(3), 2)
        finally:
            conn.close()

        # Verify /matches renders tournament table button & modal data
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id
            resp = client.get("/matches")
            self.assertEqual(resp.status_code, 200)
            html = resp.get_data(as_text=True)
            self.assertIn("match-tournament-table-btn", html)
            self.assertIn("tournament-standings-modal", html)
            self.assertIn("tournamentStandingsByDate", html)


if __name__ == "__main__":
    unittest.main()
