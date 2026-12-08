from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from scripts.accounts.auth import register_user
from scripts.accounts.betting import (
    build_lineup_betting_summary,
    cast_match_bet,
    get_active_locked_lineup,
    lock_match_lineup,
)
from scripts.accounts.database import (
    approve_user,
    get_accounts_connection,
    mark_email_verified,
    update_user_role,
)
from scripts.utils.timezone import COLOGNE_TZ
from web.app import app


class MatchBettingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_accounts_db = Path(self.temp_dir.name) / "test_accounts.db"
        self.test_rb48_db = Path(self.temp_dir.name) / "test_rb48.db"
        self.test_planner_db = Path(self.temp_dir.name) / "test_planner.db"

        prod_rb48 = Path(__file__).resolve().parents[1] / "data" / "rb48.db"
        if prod_rb48.exists():
            shutil.copy2(prod_rb48, self.test_rb48_db)

        self._prev_env = {
            k: os.environ.get(k)
            for k in ("RB48_ACCOUNTS_DATABASE_FILE", "RB48_DATABASE_FILE", "RB48_PLANNER_DATABASE_FILE")
        }
        os.environ["RB48_ACCOUNTS_DATABASE_FILE"] = str(self.test_accounts_db)
        os.environ["RB48_DATABASE_FILE"] = str(self.test_rb48_db)
        os.environ["RB48_PLANNER_DATABASE_FILE"] = str(self.test_planner_db)

        self.admin_id, _ = register_user("admin_bet", "admin_bet@example.com", "pw123456", role="admin")
        self.user1_id, _ = register_user("user_bet1", "u1@example.com", "pw123456", role="user")
        self.user2_id, _ = register_user("user_bet2", "u2@example.com", "pw123456", role="user")

        conn = get_accounts_connection()
        try:
            mark_email_verified(conn, self.admin_id)
            approve_user(conn, self.admin_id, True)
            update_user_role(conn, self.admin_id, "admin")

            mark_email_verified(conn, self.user1_id)
            approve_user(conn, self.user1_id, True)
            conn.execute("UPDATE users SET attendance_name = 'Alice' WHERE id = ?", (self.user1_id,))

            mark_email_verified(conn, self.user2_id)
            approve_user(conn, self.user2_id, True)
            conn.execute("UPDATE users SET attendance_name = 'Bob' WHERE id = ?", (self.user2_id,))
            conn.commit()
        finally:
            conn.close()

        app.config["TESTING"] = True
        self.app = app

    def tearDown(self):
        for k, v in self._prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.temp_dir.cleanup()

    def test_lock_bet_link_and_history_two_teams(self):
        future_dt = datetime.now(COLOGNE_TZ) + timedelta(days=2)
        future_date = future_dt.strftime("%Y-%m-%d")
        teams_payload = [
            {"label": "Team A", "players": [1, 2], "rating": 1520.0, "rd": 80.0},
            {"label": "Team B", "players": [3, 4], "rating": 1480.0, "rd": 80.0},
        ]

        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id

            resp = client.post("/match-center", data={
                "action": "lock_lineup",
                "teams_json": json.dumps(teams_payload),
                "lock_match_date": future_date,
                "lock_kickoff_time": "20:00",
                "pitch": "box",
                "rating_type": "total",
                "lineup_title": "Test Spieltag",
            })
            self.assertEqual(resp.status_code, 200)
            html = resp.get_data(as_text=True)
            self.assertIn("locked-lineup-card", html)
            self.assertIn("Mitglieder-Prognose", html)
            self.assertIn("Glicko-2 Prognose", html)
            self.assertIn("team_a", html)

            acc_conn = get_accounts_connection()
            try:
                lineup = get_active_locked_lineup(acc_conn)
                self.assertIsNotNone(lineup)
                lineup_id = lineup["id"]
            finally:
                acc_conn.close()

            with client.session_transaction() as sess:
                sess["user_id"] = self.user1_id
            b_resp = client.post(
                f"/api/match-center/lineups/{lineup_id}/bet",
                json={"prob_a": 60, "prob_draw": 10, "prob_b": 30},
            )
            self.assertEqual(b_resp.status_code, 200)
            b_data = b_resp.get_json()
            self.assertTrue(b_data["success"])
            self.assertEqual(b_data["summary"]["bet_count"], 1)
            self.assertEqual(b_data["summary"]["community_forecast"]["prob_a"], 60.0)
            self.assertEqual(b_data["summary"]["community_forecast"]["prob_draw"], 10.0)
            self.assertEqual(b_data["summary"]["community_forecast"]["prob_b"], 30.0)
            self.assertEqual(b_data["summary"]["community_forecast"]["avg_fairness"], 70.0)

            with client.session_transaction() as sess:
                sess["user_id"] = self.user2_id
            b_resp2 = client.post(
                f"/api/match-center/lineups/{lineup_id}/bet",
                json={"prob_a": 40, "prob_draw": 20, "prob_b": 40},
            )
            self.assertEqual(b_resp2.status_code, 200)
            b_data2 = b_resp2.get_json()
            self.assertEqual(b_data2["summary"]["bet_count"], 2)
            self.assertEqual(b_data2["summary"]["eligible_voter_count"], 3)
            self.assertEqual(b_data2["summary"]["actual_voter_count"], 2)
            self.assertAlmostEqual(b_data2["summary"]["participation_rate"], 0.6667, places=4)
            self.assertEqual(b_data2["summary"]["community_forecast"]["prob_a"], 50.0)
            self.assertEqual(b_data2["summary"]["community_forecast"]["prob_draw"], 15.0)
            self.assertEqual(b_data2["summary"]["community_forecast"]["prob_b"], 35.0)
            self.assertEqual(len(b_data2["summary"]["bets"]), 2)

            acc_conn = get_accounts_connection()
            try:
                bet_rows = acc_conn.execute(
                    "SELECT lineup_voter_count, lineup_participation_rate FROM match_bets WHERE lineup_id = ?",
                    (lineup_id,),
                ).fetchall()
                self.assertEqual(len(bet_rows), 2)
                for r in bet_rows:
                    self.assertEqual(r["lineup_voter_count"], 2)
                    self.assertAlmostEqual(r["lineup_participation_rate"], 0.6667, places=4)
            finally:
                acc_conn.close()

            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id
            save_resp = client.post("/match-center", data={
                "action": "save",
                "date": future_date,
                "pitch": "box",
                "team_a": ["1", "2"],
                "team_b": ["3", "4"],
                "goals_a": "5",
                "goals_b": "3",
            })
            self.assertEqual(save_resp.status_code, 200)

            m_resp = client.get("/matches")
            self.assertEqual(m_resp.status_code, 200)
            m_html = m_resp.get_data(as_text=True)
            self.assertIn("match-bet-history-btn", m_html)
            self.assertIn("openHistoryBetsModal", m_html)

    def test_betting_closes_at_kickoff_and_tournament_ranking(self):
        acc_conn = get_accounts_connection()
        try:
            past_kickoff = (datetime.now(COLOGNE_TZ) - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M")
            lid_past = lock_match_lineup(
                acc_conn,
                match_date="2026-12-01",
                pitch="box",
                num_teams=2,
                rating_type="total",
                kickoff_at=past_kickoff,
                teams=[{"label": "Team A", "players": [1]}, {"label": "Team B", "players": [2]}],
                glicko_forecast={"mode": "two_team", "prob_a": 50.0, "prob_b": 50.0},
            )
            with self.assertRaises(ValueError):
                cast_match_bet(acc_conn, lid_past, self.user1_id, prob_a=50, prob_draw=0, prob_b=50)

            future_kickoff = (datetime.now(COLOGNE_TZ) + timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
            lid_tourn = lock_match_lineup(
                acc_conn,
                match_date="2026-12-10",
                pitch="box",
                num_teams=3,
                rating_type="total",
                kickoff_at=future_kickoff,
                teams=[
                    {"label": "Team A", "players": [1]},
                    {"label": "Team B", "players": [2]},
                    {"label": "Team C", "players": [3]},
                ],
                glicko_forecast={
                    "mode": "tournament",
                    "teams": [
                        {"label": "Team A", "prob": 36.0, "rank": 1, "rating": 1550.0},
                        {"label": "Team B", "prob": 33.0, "rank": 2, "rating": 1500.0},
                        {"label": "Team C", "prob": 31.0, "rank": 3, "rating": 1450.0},
                    ],
                },
            )
            with self.assertRaises(ValueError):
                cast_match_bet(acc_conn, lid_tourn, self.user1_id, tournament_ranks=["Team A", "Team A", "Team C"])

            cast_match_bet(acc_conn, lid_tourn, self.user1_id, tournament_ranks=["Team B", "Team A", "Team C"])
            lineup = get_active_locked_lineup(acc_conn)
            summary = build_lineup_betting_summary(acc_conn, lineup, current_user_id=self.user1_id)
            self.assertEqual(summary["community_forecast"]["mode"], "tournament")
            self.assertEqual(summary["community_forecast"]["teams"][0]["label"], "Team B")
            self.assertEqual(summary["community_forecast"]["teams"][0]["first_place_pct"], 100.0)
        finally:
            acc_conn.close()


if __name__ == "__main__":
    unittest.main()
