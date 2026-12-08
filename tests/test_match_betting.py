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
    get_nostradamus_leaderboard,
    lock_match_lineup,
    score_two_team_bet,
)
from scripts.analysis.achievements import _eval_nostradamus
from scripts.database.database import get_connection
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
            self.assertNotIn("Glicko-2 Prognose", html)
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
            # Admin (has glicko_user) sees Glicko-2 comparison on /matches
            self.assertIn('"glicko_forecast":', m_html)
            self.assertIn("🤖", m_html)

            # Regular user (no glicko_user) does NOT see Glicko-2 forecast on /matches
            with client.session_transaction() as sess:
                sess["user_id"] = self.user1_id
            m_user_resp = client.get("/matches")
            self.assertEqual(m_user_resp.status_code, 200)
            m_user_html = m_user_resp.get_data(as_text=True)
            self.assertIn("match-bet-history-btn", m_user_html)
            self.assertNotIn('"glicko_forecast":', m_user_html)

            # Nostradamus leaderboard reflects Team A win (Alice=3 pts, Bob=0 pts)
            n_resp = client.get("/stats/nostradamus")
            self.assertEqual(n_resp.status_code, 200)
            n_html = n_resp.get_data(as_text=True)
            self.assertIn("Nostradamus Challenge", n_html)
            self.assertIn("Alice", n_html)

    def test_nostradamus_scoring_and_achievement(self):
        # 2-team scoring thresholds
        self.assertEqual(score_two_team_bet(60, 10, 30, "a"), 3)
        self.assertEqual(score_two_team_bet(45, 20, 35, "a"), 2)
        self.assertEqual(score_two_team_bet(30, 10, 60, "a"), 0)
        self.assertEqual(score_two_team_bet(20, 55, 25, "draw"), 3)
        self.assertEqual(score_two_team_bet(35, 30, 35, "draw"), 2)
        self.assertEqual(score_two_team_bet(40, 20, 40, "draw"), 1)
        self.assertEqual(score_two_team_bet(45, 10, 45, "draw"), 0)

        # Achievement unlock at >= 10 points
        acc_conn = get_accounts_connection()
        main_conn = get_connection()
        try:
            acc_conn.execute("UPDATE users SET player_id = 1 WHERE id = ?", (self.user1_id,))
            acc_conn.commit()
            with self.app.test_client() as client:
                with client.session_transaction() as sess:
                    sess["user_id"] = self.admin_id
                for idx in range(4):
                    d_str = f"2026-12-0{idx + 1}"
                    fut = (datetime.now(COLOGNE_TZ) + timedelta(days=idx + 1)).strftime("%Y-%m-%d %H:%M")
                    lid = lock_match_lineup(
                        acc_conn,
                        match_date=d_str,
                        pitch="box",
                        num_teams=2,
                        rating_type="total",
                        kickoff_at=fut,
                        teams=[{"label": "Team A", "players": [1, 2]}, {"label": "Team B", "players": [3, 4]}],
                        glicko_forecast={},
                    )
                    cast_match_bet(acc_conn, lid, self.user1_id, prob_a=70, prob_draw=0, prob_b=30)
                    client.post("/match-center", data={
                        "action": "save",
                        "date": d_str,
                        "pitch": "box",
                        "team_a": ["1", "2"],
                        "team_b": ["3", "4"],
                        "goals_a": "3",
                        "goals_b": "1",
                    })
            board = get_nostradamus_leaderboard(acc_conn, main_conn)
            alice_row = next(r for r in board if r["user_id"] == self.user1_id)
            self.assertEqual(alice_row["points"], 12)
            ach = _eval_nostradamus(1, main_conn, acc_conn)
            self.assertEqual(ach["id"], "nostradamus")
            self.assertTrue(ach["unlocked"])
            self.assertEqual(ach["tier"], "bronze")
        finally:
            acc_conn.close()
            main_conn.close()

    def test_non_glicko_user_cannot_see_ratings_and_admin_gets_drag_and_png_copy(self):
        future_date = (datetime.now(COLOGNE_TZ) + timedelta(days=2)).strftime("%Y-%m-%d")
        teams_payload = [
            {"label": "Team A", "players": [1, 2], "rating": 1520.0, "rd": 80.0},
            {"label": "Team B", "players": [3, 4], "rating": 1480.0, "rd": 80.0},
        ]

        with self.app.test_client() as client:
            # 1. Admin locks lineup and generates teams -> sees Glicko ratings, drag & drop, and PNG copy
            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id
            client.post("/match-center", data={
                "action": "lock_lineup",
                "teams_json": json.dumps(teams_payload),
                "lock_match_date": future_date,
                "lock_kickoff_time": "20:00",
                "pitch": "box",
                "rating_type": "total",
            })
            admin_gen = client.post("/match-center", data={
                "action": "generate",
                "mode": "total",
                "pitch": "box",
                "players": ["1", "2", "3", "4"],
            })
            self.assertEqual(admin_gen.status_code, 200)
            admin_html = admin_gen.get_data(as_text=True)
            self.assertIn("suggested-rating-diff-val", admin_html)
            self.assertIn('draggable="true"', admin_html)
            self.assertIn("copy-suggested-teams-img-btn", admin_html)
            self.assertIn("copy-locked-teams-img-btn", admin_html)

            # 2. Regular user (without glicko_user) sees zero rating/RD numbers in generated or locked teams
            with client.session_transaction() as sess:
                sess["user_id"] = self.user1_id
            user_gen = client.post("/match-center", data={
                "action": "generate",
                "mode": "total",
                "pitch": "box",
                "players": ["1", "2", "3", "4"],
            })
            self.assertEqual(user_gen.status_code, 200)
            user_html = user_gen.get_data(as_text=True)
            self.assertNotIn("suggested-rating-diff-val", user_html)
            self.assertNotIn("suggested-team-rating-meta", user_html)
            self.assertNotIn("1520.0", user_html)
            self.assertNotIn("1480.0", user_html)
            self.assertIn("copy-suggested-teams-img-btn", user_html)
            self.assertIn("copy-locked-teams-img-btn", user_html)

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
            self.assertEqual(summary["user_bet"]["tournament_probs"], {"Team B": 55.0, "Team A": 33.0, "Team C": 12.0})

            # Probability-based tournament bet derives implicit 1./2./3. ranking
            res_tourn = cast_match_bet(
                acc_conn,
                lid_tourn,
                self.user2_id,
                tournament_probs={"Team A": 25, "Team B": 55, "Team C": 20},
            )
            self.assertEqual(res_tourn["tournament_ranks"], ["Team B", "Team A", "Team C"])
            summary2 = build_lineup_betting_summary(acc_conn, lineup, current_user_id=self.user2_id)
            self.assertEqual(summary2["user_bet"]["tournament_probs"]["Team B"], 55.0)
            self.assertEqual(summary2["community_forecast"]["teams"][0]["label"], "Team B")
            self.assertEqual(summary2["community_forecast"]["teams"][0]["avg_prob"], 55.0)

            with self.app.test_client() as client:
                with client.session_transaction() as sess:
                    sess["user_id"] = self.user1_id
                t_page = client.get("/match-center")
                self.assertEqual(t_page.status_code, 200)
                t_html = t_page.get_data(as_text=True)
                self.assertIn("bet-tournament-simple", t_html)
                self.assertIn("bet-tournament-detailed-toggle", t_html)
                self.assertIn("bet-tprob-pin-btn", t_html)
        finally:
            acc_conn.close()


if __name__ == "__main__":
    unittest.main()
