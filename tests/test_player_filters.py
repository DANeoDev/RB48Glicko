"""Tests for personal player stats navigation and teammate/opponent filtering."""

import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest

from scripts.accounts.auth import pass_psychology_test, register_user
from scripts.accounts.database import approve_user, get_accounts_connection, mark_email_verified, update_user_role
from scripts.database.database import get_connection
from scripts.database.db_players import get_players
from scripts.frontend.view_models import build_match_history
from scripts.glicko.glicko2 import TOTAL
from web.app import app


class TestPlayerFilters(unittest.TestCase):
    """Test suite for /my-stats, player profile filters, and structured match history metadata."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_accounts_db = Path(self.temp_dir.name) / "test_accounts.db"
        self.test_rb48_db = Path(self.temp_dir.name) / "test_rb48.db"
        prod_rb48 = Path(__file__).resolve().parents[1] / "data" / "rb48.db"
        if prod_rb48.exists():
            shutil.copy2(prod_rb48, self.test_rb48_db)
        os.environ["RB48_ACCOUNTS_DATABASE_FILE"] = str(self.test_accounts_db)
        os.environ["RB48_DATABASE_FILE"] = str(self.test_rb48_db)
        self.client = app.test_client()

    def tearDown(self):
        os.environ.pop("RB48_ACCOUNTS_DATABASE_FILE", None)
        os.environ.pop("RB48_DATABASE_FILE", None)
        self.temp_dir.cleanup()

    def create_user_session(self, role="user", verified=True, approved=True, psychology_passed=True, player_id=None):
        unique_name = f"filter_user_{int(time.time() * 1000000)}"
        email = f"{unique_name}@example.com"
        user_id, _ = register_user(unique_name, email, "password123", role=role)

        connection = get_accounts_connection()
        try:
            if verified:
                mark_email_verified(connection, user_id)
            if approved or role in ("admin", "webmaster"):
                approve_user(connection, user_id, approved=True)
            if role != "user":
                update_user_role(connection, user_id, role)
            if player_id is not None:
                connection.execute("UPDATE users SET player_id = ? WHERE id = ?", (player_id, user_id))
                connection.commit()
        finally:
            connection.close()

        if psychology_passed:
            pass_psychology_test(user_id)

        return user_id

    def test_my_stats_redirect_unlinked(self):
        user_id = self.create_user_session(player_id=None)
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id

        resp = self.client.get("/my-stats", follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/settings", resp.location)

    def test_my_stats_redirect_linked(self):
        user_id = self.create_user_session(player_id=1)
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id

        resp = self.client.get("/my-stats", follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/player/1", resp.location)

    def test_build_match_history_player_metadata(self):
        conn = get_connection()
        try:
            players = get_players(conn)
            matches = build_match_history(conn, players, player_id=1, rating_type=TOTAL)
            self.assertGreater(len(matches), 0)
            for m in matches:
                self.assertIn("own_team_ids", m)
                self.assertIn("opp_team_ids", m)
                self.assertIn("is_win", m)
                self.assertIn("is_loss", m)
                self.assertIn("is_draw", m)
                self.assertNotIn(1, m["own_team_ids"])
                self.assertNotIn(1, m["opp_team_ids"])
                if m["is_win"]:
                    self.assertGreater(m["goals_for"], m["goals_against"])
                elif m["is_loss"]:
                    self.assertLess(m["goals_for"], m["goals_against"])
        finally:
            conn.close()

    def test_player_profile_filter_card_rendering(self):
        user_id = self.create_user_session(player_id=1)
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id

        resp = self.client.get("/player/1")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn("filter-drawer", html)
        self.assertIn("drawer-teammate-tags", html)
        self.assertIn("drawer-opponent-tags", html)
        self.assertIn("popover-teammate", html)
        self.assertIn("popover-opponent", html)
        self.assertIn("search-input-teammate", html)
        self.assertIn("search-input-opponent", html)
        self.assertIn("player-list-teammate", html)
        self.assertIn("player-list-opponent", html)
        self.assertIn("btn-add-teammate", html)
        self.assertIn("btn-add-opponent", html)
        self.assertIn("active-filters-banner", html)
        self.assertIn("PlayerFilter", html)
        self.assertIn("corr-modal", html)
        self.assertIn("correlation-map-toggle", html)
        self.assertIn("PlayerCorrelationMap", html)
        self.assertIn("corr-chart-container", html)
        self.assertIn("correlation_map.js", html)
        self.assertIn("player_filters.js", html)

        # Match history DOM structure
        self.assertIn("match-history", html)
        self.assertIn("match-info", html)
        self.assertIn("team team-a", html)
        self.assertIn("team team-b", html)
        self.assertIn("score", html)
        self.assertIn("match-player", html)
        self.assertIn("match-details", html)

    def test_player_profile_with_filter_query_params(self):
        user_id = self.create_user_session(player_id=1)
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id

        resp = self.client.get("/player/1?teammates=2&opponents=9")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Performance Übersicht", html)
        self.assertIn("Persönliche Spielhistorie", html)
        self.assertIn("corr-modal", html)

    def test_correlation_map_deltas_include_negative_sums(self):
        conn = get_connection()
        try:
            players = get_players(conn)
            matches = build_match_history(conn, players, player_id=1, rating_type=TOTAL)
            self.assertGreater(len(matches), 0)

            # Check individual_player_delta signs match match results
            for m in matches:
                delta = m.get("individual_player_delta")
                if delta is not None:
                    if m["is_win"]:
                        self.assertGreater(delta, 0.0)
                    elif m["is_loss"]:
                        self.assertLess(delta, 0.0)

            # Check that teammate delta sum produces both positive and negative values across teammates
            teammate_deltas = {}
            for m in matches:
                match_delta = m.get("individual_player_delta", 0.0) or 0.0
                for tid in m["own_team_ids"]:
                    teammate_deltas[tid] = teammate_deltas.get(tid, 0.0) + match_delta

            has_negative = any(d < 0 for d in teammate_deltas.values())
            self.assertTrue(has_negative, "Teammate deltas must include negative sums for losing teammate records")
        finally:
            conn.close()

        # Also check page HTML renders the updated table header
        user_id = self.create_user_session(player_id=1)
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id
        resp = self.client.get("/player/1")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Δ E-Rating", html)

    def test_player_profile_outcome_colors_and_recent_months_table(self):
        user_id = self.create_user_session(player_id=1)
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id

        resp = self.client.get("/player/1")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("performance-tables-grid", html)
        self.assertIn("recent-performance-card", html)
        self.assertIn("recent-months-select", html)
        self.assertIn("recent-ratings-table", html)
        self.assertIn('<option value="3" selected>', html)
        self.assertTrue(
            ("match-outcome-win" in html)
            or ("match-outcome-loss" in html)
            or ("match-outcome-draw" in html)
        )

        # Verify ?months=6 selects 6 months server-side
        resp6 = self.client.get("/player/1?months=6")
        self.assertEqual(resp6.status_code, 200)
        self.assertIn('<option value="6" selected>', resp6.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()

