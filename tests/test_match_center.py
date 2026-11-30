import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

from scripts.accounts.auth import register_user
from scripts.accounts.database import get_accounts_connection, mark_email_verified, update_user_role, approve_user
from scripts.database.database import get_connection
from scripts.database.db_players import get_players
from scripts.glicko.glicko2 import TOTAL
from scripts.matches.match_entry import create_new_player
from scripts.matchmaking.match_parser import normalize_player_name, resolve_player_names
from scripts.matchmaking.matchmaker import generate_match
from web.app import app


class MatchCenterFrontendTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_accounts_db = Path(self.temp_dir.name) / "test_accounts.db"
        self.test_rb48_db = Path(self.temp_dir.name) / "test_rb48.db"
        self.test_planner_db = Path(self.temp_dir.name) / "test_planner.db"
        prod_rb48 = Path(__file__).resolve().parents[1] / "data" / "rb48.db"
        if prod_rb48.exists():
            shutil.copy2(prod_rb48, self.test_rb48_db)
        os.environ["RB48_ACCOUNTS_DATABASE_FILE"] = str(self.test_accounts_db)
        os.environ["RB48_DATABASE_FILE"] = str(self.test_rb48_db)
        os.environ["RB48_PLANNER_DATABASE_FILE"] = str(self.test_planner_db)

        self.app = app
        unique_name = f"mc_admin_{int(time.time() * 1000000)}"
        self.admin_id, _ = register_user(unique_name, f"{unique_name}@example.com", "adminpass123", role="admin")
        user_name = f"mc_user_{int(time.time() * 1000000)}"
        self.user_id, _ = register_user(user_name, f"{user_name}@example.com", "userpass123", role="user")
        conn = get_accounts_connection()
        try:
            mark_email_verified(conn, self.admin_id)
            update_user_role(conn, self.admin_id, "admin")
            mark_email_verified(conn, self.user_id)
            approve_user(conn, self.user_id, True)
        finally:
            conn.close()

    def tearDown(self):
        os.environ.pop("RB48_ACCOUNTS_DATABASE_FILE", None)
        os.environ.pop("RB48_DATABASE_FILE", None)
        os.environ.pop("RB48_PLANNER_DATABASE_FILE", None)
        self.temp_dir.cleanup()

    def test_match_center_uses_one_frontend_implementation(self):
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id

            response = client.get("/match-center")

            self.assertEqual(response.status_code, 200)
            self.assertIn(b"window.matchCenterPlayers", response.data)
            self.assertIn(b"match_center.css", response.data)
            self.assertIn(b"match_center.js", response.data)
            self.assertNotIn(b"add_player_modal.js", response.data)
            self.assertNotIn(b"match_save_feedback.js", response.data)
            self.assertNotIn(b"match_center_navigation.js", response.data)
            self.assertNotIn(b'id="use-imported"', response.data)
            self.assertNotIn(b'id="fairer-imported"', response.data)

            css_response = client.get("/static/match_center.css")
            js_response = client.get("/static/match_center.js")
            self.assertEqual(css_response.status_code, 200)
            self.assertEqual(js_response.status_code, 200)
            self.assertNotIn(b"var(--green)", css_response.data)
            self.assertNotIn(b"var(--green-dark)", css_response.data)
            css_response.close()
            js_response.close()

    def test_match_center_post_generate_action(self):
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id

            response = client.post("/match-center", data={
                "action": "generate",
                "mode": "total",
                "pitch": "box",
                "players": ["1", "2"],
            })
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"window.matchCenterPlayers", response.data)

    def test_regular_user_access_shows_only_matchmaker(self):
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.user_id

            response = client.get("/match-center")
            self.assertEqual(response.status_code, 200)
            html = response.get_data(as_text=True)
            self.assertIn("matchmaker-details", html)
            # Matchmaker drawer is open by default for regular users
            self.assertIn('<details id="matchmaker-details" open>', html)
            # Admin-only sections are omitted
            self.assertNotIn("parser-details", html)
            self.assertNotIn('id="match-form"', html)
            self.assertNotIn('id="transfer-teams-btn"', html)
            self.assertNotIn('id="conflict-modal"', html)
            self.assertNotIn('id="add-modal"', html)

    def test_regular_user_can_generate_and_reroll_matchmaker(self):
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.user_id

            response = client.post("/match-center", data={
                "action": "generate",
                "mode": "total",
                "pitch": "box",
                "players": ["1", "2"],
            })
            self.assertEqual(response.status_code, 200)
            html = response.get_data(as_text=True)
            self.assertIn("suggested-teams", html)
            self.assertNotIn("transfer-teams-btn", html)

    def test_regular_user_cannot_perform_admin_actions(self):
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.user_id

            # Save attempt via form POST
            response = client.post("/match-center", data={
                "action": "save",
                "date": "2026-11-15",
                "pitch": "box",
                "team_a": ["1"],
                "team_b": ["2"],
                "goals_a": "5",
                "goals_b": "3",
            })
            self.assertEqual(response.status_code, 200)
            self.assertIn("Administrator-Rechte erforderlich", response.get_data(as_text=True))

            # Save batch attempt via XHR JSON
            response_xhr = client.post(
                "/match-center",
                json={"action": "save_batch", "matches": []},
                headers={"X-Requested-With": "XMLHttpRequest"}
            )
            self.assertEqual(response_xhr.status_code, 403)
            self.assertFalse(response_xhr.get_json()["success"])

            # Parse attempt via form POST
            response_parse = client.post("/match-center", data={
                "action": "parse_source",
                "source_text": "Team A: Player 1\nTeam B: Player 2",
            })
            self.assertIn("Administrator-Rechte erforderlich", response_parse.get_data(as_text=True))

    def test_match_center_js_syntax_is_valid(self):
        node_path = shutil.which("node")
        if node_path:
            js_file = os.path.join(self.app.root_path, "static", "match_center.js")
            result = subprocess.run(
                [node_path, "-c", js_file],
                capture_output=True,
                text=True
            )
            self.assertEqual(
                result.returncode,
                0,
                f"JavaScript syntax error in match_center.js:\n{result.stderr}"
            )

    def test_normalize_player_name(self):
        self.assertEqual(normalize_player_name("[M] Daniel"), "Daniel")
        self.assertEqual(normalize_player_name("Daniel [M]"), "Daniel")
        self.assertEqual(normalize_player_name("  [m]  Konsti   Müller  "), "Konsti Müller")
        self.assertEqual(normalize_player_name("Dennis"), "Dennis")

    def test_resolve_player_names(self):
        players = {
            1: {"aliases": ["Daniel", "Dani"], "positions": ["MID"]},
            2: {"aliases": ["Konsti"], "positions": ["ATT"]},
            3: {"aliases": ["Konsti Müller"], "positions": ["DEF"]},
        }
        verified, conflicts, unmatched = resolve_player_names(["[M] Daniel", "Konsti", "Unknown Guy"], players)
        self.assertIn(1, verified)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["name"], "Konsti")
        self.assertEqual(len(unmatched), 1)
        self.assertEqual(unmatched[0]["name"], "Unknown Guy")

    def test_matchmaker_generation(self):
        players = {
            1: {"aliases": ["Player 1"], "positions": ["GK"]},
            2: {"aliases": ["Player 2"], "positions": ["DEF"]},
            3: {"aliases": ["Player 3"], "positions": ["MID"]},
            4: {"aliases": ["Player 4"], "positions": ["ATT"]},
        }
        ratings = {
            1: {TOTAL: {"rating": 1500.0, "rd": 200.0, "sigma": 0.06}},
            2: {TOTAL: {"rating": 1520.0, "rd": 180.0, "sigma": 0.06}},
            3: {TOTAL: {"rating": 1480.0, "rd": 190.0, "sigma": 0.06}},
            4: {TOTAL: {"rating": 1500.0, "rd": 200.0, "sigma": 0.06}},
        }
        result = generate_match([1, 2, 3, 4], players, ratings, TOTAL, seed=42)
        self.assertIsNotNone(result)
        self.assertEqual(result["num_teams"], 2)
        self.assertEqual(len(result["teams"]), 2)
        self.assertEqual(len(result["team_a"]) + len(result["team_b"]), 4)
        self.assertIn("rating_difference", result)
        self.assertIn("position_penalty", result)

    def test_matchmaker_multi_team_generation(self):
        # 9 players -> 3 balanced teams of 3, 3 GKs split 1 per team
        players = {
            1: {"aliases": ["P1"], "positions": ["GK"]},
            2: {"aliases": ["P2"], "positions": ["GK"]},
            3: {"aliases": ["P3"], "positions": ["GK"]},
            4: {"aliases": ["P4"], "positions": ["DEF"]},
            5: {"aliases": ["P5"], "positions": ["DEF"]},
            6: {"aliases": ["P6"], "positions": ["DEF"]},
            7: {"aliases": ["P7"], "positions": ["ATT"]},
            8: {"aliases": ["P8"], "positions": ["ATT"]},
            9: {"aliases": ["P9"], "positions": ["ATT"]},
        }
        ratings = {
            pid: {TOTAL: {"rating": 1400.0 + (pid * 25.0), "rd": 100.0, "sigma": 0.06}}
            for pid in players
        }
        res3 = generate_match(list(players.keys()), players, ratings, TOTAL, seed=7, calibrations={}, num_teams=3)
        self.assertIsNotNone(res3)
        self.assertEqual(res3["num_teams"], 3)
        self.assertEqual([t["label"] for t in res3["teams"]], ["Team A", "Team B", "Team C"])
        self.assertEqual([len(t["players"]) for t in res3["teams"]], [3, 3, 3])
        all_pids = [pid for t in res3["teams"] for pid in t["players"]]
        self.assertEqual(sorted(all_pids), list(range(1, 10)))

        # Fewer players than teams returns None
        self.assertIsNone(generate_match([1, 2], players, ratings, TOTAL, seed=7, calibrations={}, num_teams=3))

        # 16 players -> 4 balanced teams of 4 (exercises hill-climbing path)
        players16 = {pid: {"aliases": [f"P{pid}"], "positions": ["MID"]} for pid in range(1, 17)}
        ratings16 = {pid: {TOTAL: {"rating": 1400.0 + pid * 15.0, "rd": 80.0, "sigma": 0.06}} for pid in range(1, 17)}
        res4 = generate_match(list(players16.keys()), players16, ratings16, TOTAL, seed=11, calibrations={}, num_teams=4)
        self.assertIsNotNone(res4)
        self.assertEqual(res4["num_teams"], 4)
        self.assertEqual([t["label"] for t in res4["teams"]], ["Team A", "Team B", "Team C", "Team D"])
        self.assertEqual([len(t["players"]) for t in res4["teams"]], [4, 4, 4, 4])

    def test_match_center_post_generate_three_teams(self):
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.user_id

            resp = client.post("/match-center", data={
                "action": "generate",
                "mode": "total",
                "pitch": "box",
                "num_teams": "3",
                "players": [str(i) for i in range(1, 10)],
            })
            self.assertEqual(resp.status_code, 200)
            html = resp.get_data(as_text=True)
            self.assertIn("matchmaker-options-toggle", html)
            self.assertIn("3 Teams", html)
            self.assertIn("<h3>Team A</h3>", html)
            self.assertIn("<h3>Team B</h3>", html)
            self.assertIn("<h3>Team C</h3>", html)
            self.assertIn('name="num_teams" value="3"', html)

            # Selecting fewer players than requested teams shows validation message
            resp_err = client.post("/match-center", data={
                "action": "generate",
                "mode": "total",
                "pitch": "box",
                "num_teams": "3",
                "players": ["1", "2"],
            })
            self.assertEqual(resp_err.status_code, 200)
            self.assertIn("mindestens 3 Spieler", resp_err.get_data(as_text=True))

    def test_apply_current_planner_includes_waitlist_for_three_or_more_teams(self):
        from scripts.database.database import get_connection
        from scripts.database.db_players import get_players
        from scripts.planner.database import add_guest_rsvp, create_event, get_planner_connection

        main_conn = get_connection()
        try:
            players = get_players(main_conn)
            pids = sorted(players.keys())[:6]
            self.assertEqual(len(pids), 6)
            p_names = [players[pid]["aliases"][0] for pid in pids]
        finally:
            main_conn.close()

        p_conn = get_planner_connection()
        try:
            ev_id = create_event(p_conn, "2099-12-31 19:00", "box", max_players=4, title="Turnierabend")
            for pname in p_names:
                add_guest_rsvp(p_conn, ev_id, pname)
        finally:
            p_conn.close()

        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.user_id

            # 2 teams -> only active roster (4 players)
            resp2 = client.post("/match-center", data={"action": "apply_current_planner", "num_teams": "2"})
            self.assertEqual(resp2.status_code, 200)
            html2 = resp2.get_data(as_text=True)
            self.assertIn("4 Spieler markiert", html2)
            self.assertIn("data-all-player-ids", html2)

            # 3 teams -> all attending players including waitlist (6 players)
            resp3 = client.post("/match-center", data={"action": "apply_current_planner", "num_teams": "3"})
            self.assertEqual(resp3.status_code, 200)
            html3 = resp3.get_data(as_text=True)
            self.assertIn("6 Spieler markiert", html3)

    def test_matchmaker_standard_std_and_rd_balance(self):
        from scripts.matchmaking.matchmaker import generate_match

        players = {pid: {"aliases": [f"P{pid}"], "positions": ["MID"]} for pid in range(1, 13)}
        spec = {
            1: (1700.0, 60.0),
            2: (1300.0, 60.0),
            3: (1700.0, 240.0),
            4: (1300.0, 240.0),
            5: (1500.0, 60.0),
            6: (1500.0, 60.0),
            7: (1500.0, 60.0),
            8: (1500.0, 60.0),
            9: (1500.0, 240.0),
            10: (1500.0, 240.0),
            11: (1500.0, 240.0),
            12: (1500.0, 240.0),
        }
        ratings = {
            pid: {TOTAL: {"rating": r, "rd": rd, "sigma": 0.06}}
            for pid, (r, rd) in spec.items()
        }
        res = generate_match(list(players.keys()), players, ratings, TOTAL, seed=42, calibrations={})
        self.assertIsNotNone(res)
        self.assertEqual(res["rating_difference"], 0.0)
        self.assertEqual(res["rating_std_difference"], 0.0)
        self.assertEqual(res["rd_difference"], 0.0)

    def test_matchmaker_pair_rotation_time_decay(self):
        import sqlite3
        from datetime import datetime, timedelta
        from scripts.matchmaking.matchmaker import _load_pair_familiarity, generate_match

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("CREATE TABLE matches (match_id INTEGER PRIMARY KEY, date TEXT)")
            conn.execute("CREATE TABLE match_players (match_id INTEGER, player_id INTEGER, team TEXT)")
            recent = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
            old = (datetime.now() - timedelta(days=365)).strftime("%Y-%m-%d %H:%M:%S")
            for mid in (1, 2, 3):
                conn.execute("INSERT INTO matches (match_id, date) VALUES (?, ?)", (mid, recent))
                for pid, team in [(1, "a"), (2, "a"), (3, "b"), (4, "b"), (5, "a"), (6, "a"), (7, "b"), (8, "b")]:
                    conn.execute("INSERT INTO match_players (match_id, player_id, team) VALUES (?, ?, ?)", (mid, pid, team))
            conn.execute("INSERT INTO matches (match_id, date) VALUES (4, ?)", (old,))
            for pid, team in [(1, "a"), (3, "a"), (2, "b"), (4, "b")]:
                conn.execute("INSERT INTO match_players (match_id, player_id, team) VALUES (4, ?, ?)", (pid, team))
            conn.commit()

            fam = _load_pair_familiarity(list(range(1, 9)), connection=conn)
            self.assertGreater(fam[(1, 2)], fam[(1, 3)])

            players = {pid: {"aliases": [f"P{pid}"], "positions": ["MID"]} for pid in range(1, 9)}
            ratings = {pid: {TOTAL: {"rating": 1500.0, "rd": 80.0, "sigma": 0.06}} for pid in range(1, 9)}
            res = generate_match(
                list(range(1, 9)),
                players,
                ratings,
                TOTAL,
                seed=7,
                calibrations={},
                rotate_pairs=True,
                pair_familiarity=fam,
            )
            self.assertIsNotNone(res)
            self.assertTrue(res["rotate_pairs"])
            team_sets = [set(t["players"]) for t in res["teams"]]
            self.assertFalse(any({1, 2}.issubset(ts) for ts in team_sets))
        finally:
            conn.close()

    def test_match_center_post_rotate_pairs(self):
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.user_id

            resp = client.post("/match-center", data={
                "action": "generate",
                "mode": "total",
                "pitch": "box",
                "rotate_pairs": "1",
                "players": ["1", "2", "3", "4"],
            })
            self.assertEqual(resp.status_code, 200)
            html = resp.get_data(as_text=True)
            self.assertIn("matchmaker-rotate-pairs", html)
            self.assertIn("checked", html)
            self.assertIn("Paar-Vertrautheit:", html)
            self.assertIn('name="rotate_pairs" value="1"', html)

    def test_matchmaker_gk_disabled_by_default_and_optional(self):
        from scripts.matchmaking.matchmaker import _considered_positions, _position_penalty, generate_match

        players = {
            1: {"aliases": ["P1"], "positions": ["GK", "DEF"]},
            2: {"aliases": ["P2"], "positions": ["GK", "DEF"]},
            3: {"aliases": ["P3"], "positions": ["MID"]},
            4: {"aliases": ["P4"], "positions": ["MID"]},
        }
        ratings = {pid: {TOTAL: {"rating": 1500.0, "rd": 80.0, "sigma": 0.06}} for pid in players}

        # Default: GK is ignored
        self.assertLess(_position_penalty([1, 2], [3, 4], players, include_gk=False), 100)
        pos_default = _considered_positions([1, 2], players, include_gk=False)
        self.assertEqual(pos_default[1], "DEF")
        self.assertEqual(pos_default[2], "DEF")

        # Enabled: GK is distributed across teams and assigned as GK
        self.assertGreaterEqual(_position_penalty([1, 2], [3, 4], players, include_gk=True), 100)
        res = generate_match([1, 2, 3, 4], players, ratings, TOTAL, seed=7, calibrations={}, include_gk=True)
        self.assertIsNotNone(res)
        self.assertTrue(res["include_gk"])
        team_sets = [set(t["players"]) for t in res["teams"]]
        self.assertFalse(any({1, 2}.issubset(ts) for ts in team_sets))
        for team_info in res["teams"]:
            gk_count = sum(1 for pos in team_info["considered_positions"].values() if pos == "GK")
            self.assertEqual(gk_count, 1)

    def test_matchmaker_hf_331_formation(self):
        from collections import Counter
        from scripts.matchmaking.matchmaker import generate_match

        players = {}
        for pid in range(1, 5):
            players[pid] = {"aliases": [f"P{pid}"], "positions": ["DEF"]}
        for pid in range(5, 9):
            players[pid] = {"aliases": [f"P{pid}"], "positions": ["DEF", "MID"]}
        for pid in range(9, 13):
            players[pid] = {"aliases": [f"P{pid}"], "positions": ["MID", "ATT"]}
        for pid in range(13, 15):
            players[pid] = {"aliases": [f"P{pid}"], "positions": ["ATT"]}

        ratings = {pid: {TOTAL: {"rating": 1500.0, "rd": 80.0, "sigma": 0.06}} for pid in players}
        res = generate_match(list(players.keys()), players, ratings, TOTAL, seed=19, calibrations={}, pitch="hf")
        self.assertIsNotNone(res)
        self.assertEqual(res["pitch"], "hf")
        self.assertEqual(res["formation_penalty"], 0.0)
        for team_info in res["teams"]:
            counts = Counter(team_info["considered_positions"].values())
            self.assertEqual(counts["DEF"], 3)
            self.assertEqual(counts["MID"], 3)
            self.assertEqual(counts["ATT"], 1)

        # Not a hard cap: impossible 3-3-1 (all ATT) still returns valid teams
        all_att = {pid: {"aliases": [f"A{pid}"], "positions": ["ATT"]} for pid in range(1, 15)}
        res_fallback = generate_match(list(all_att.keys()), all_att, ratings, TOTAL, seed=19, calibrations={}, pitch="hf")
        self.assertIsNotNone(res_fallback)

    def test_match_center_post_include_gk_and_hf(self):
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.user_id

            resp = client.post("/match-center", data={
                "action": "generate",
                "mode": "total",
                "pitch": "hf",
                "include_gk": "1",
                "players": ["1", "2", "3", "4"],
            })
            self.assertEqual(resp.status_code, 200)
            html = resp.get_data(as_text=True)
            self.assertIn("matchmaker-include-gk", html)
            self.assertIn("matchmaker-pitch", html)
            self.assertIn('value="hf" selected', html)
            self.assertIn('name="include_gk" value="1"', html)
            self.assertIn('name="pitch" value="hf"', html)

    def test_create_player_with_main_position(self):
        from scripts.database.database import get_connection
        from scripts.database.db_players import get_players

        conn = get_connection()
        try:
            unique_name = f"Striker_{int(time.time() * 1000000)}"
            pid, _ = create_new_player(conn, unique_name, ["MID", "ATT"], calibration_level="average", main_position="ATT")
            players = get_players(conn)
            self.assertIn(pid, players)
            # In players data, main position is tagged with *
            self.assertIn("ATT*", players[pid]["positions"])
            self.assertIn("MID", players[pid]["positions"])
        finally:
            conn.close()

    def test_create_player_with_certainty_level(self):
        from scripts.database.database import get_connection
        from scripts.database.db_ratings import get_calibrations
        from scripts.matches.match_entry import CERTAINTY_LEVELS

        conn = get_connection()
        try:
            unique_name = f"Veteran_{int(time.time() * 1000000)}"
            pid, values = create_new_player(
                conn,
                unique_name,
                ["DEF"],
                calibration_level="strong",
                certainty_level="extremely_certain",
            )
            calibrations = get_calibrations(conn)
            self.assertIn(pid, calibrations)
            self.assertEqual(calibrations[pid]["rd"], 80.0)
            self.assertEqual(values["rd"], 80.0)

            # Test default uncertain
            unique_name2 = f"Rookie_{int(time.time() * 1000000)}"
            pid2, values2 = create_new_player(
                conn,
                unique_name2,
                ["ATT"],
                calibration_level="average",
            )
            calibrations = get_calibrations(conn)
            self.assertEqual(calibrations[pid2]["rd"], CERTAINTY_LEVELS["uncertain"][0])
            self.assertEqual(values2["rd"], CERTAINTY_LEVELS["uncertain"][0])
        finally:
            conn.close()

    def test_calculate_match_details_asymmetric_deltas(self):
        from scripts.frontend.view_models import calculate_match_details

        match = {
            "goals_a": 5,
            "goals_b": 3,
            "players_a": 1,
            "players_b": 1,
        }
        team_a = [1]
        team_b = [2]
        match_ratings = {
            1: {TOTAL: {"rating": 1500.0, "rd": 200.0, "sigma": 0.06}},
            2: {TOTAL: {"rating": 1700.0, "rd": 80.0, "sigma": 0.06}},
        }
        details = calculate_match_details(match, team_a, team_b, match_ratings, TOTAL)
        self.assertIsNotNone(details["delta_a"])
        self.assertIsNotNone(details["delta_b"])
        # Team A won against a stronger opponent (1700 vs 1500) with high RD (200)
        self.assertGreater(details["delta_a"], 0)
        # Team B lost with lower RD (80)
        self.assertLess(details["delta_b"], 0)
        # Because RDs and ratings differ, absolute gains/losses are not strictly identical
        self.assertNotEqual(round(details["delta_a"], 4), round(-details["delta_b"], 4))

    def test_calculate_match_details_player_specific_delta(self):
        from scripts.frontend.view_models import calculate_match_details

        match = {
            "goals_a": 4,
            "goals_b": 2,
            "players_a": 2,
            "players_b": 2,
        }
        team_a = [1, 2]
        team_b = [3, 4]
        match_ratings = {
            1: {TOTAL: {"rating": 1500.0, "rd": 250.0, "sigma": 0.06}}, # high RD
            2: {TOTAL: {"rating": 1500.0, "rd": 60.0, "sigma": 0.06}},  # low RD
            3: {TOTAL: {"rating": 1500.0, "rd": 100.0, "sigma": 0.06}},
            4: {TOTAL: {"rating": 1500.0, "rd": 100.0, "sigma": 0.06}},
        }
        details_p1 = calculate_match_details(match, team_a, team_b, match_ratings, TOTAL, player_id=1)
        details_p2 = calculate_match_details(match, team_a, team_b, match_ratings, TOTAL, player_id=2)

        self.assertIsNotNone(details_p1["player_delta"])
        self.assertIsNotNone(details_p2["player_delta"])
        # High RD player 1 should gain more rating than low RD player 2 on the same winning team
        self.assertGreater(details_p1["player_delta"], details_p2["player_delta"])
        self.assertEqual(details_p1["rating_delta"], details_p1["player_delta"])

        # Player 3 on losing Team B must have negative delta and rating_delta == player_delta
        details_p3 = calculate_match_details(match, team_a, team_b, match_ratings, TOTAL, player_id=3)
        self.assertIsNotNone(details_p3["player_delta"])
        self.assertLess(details_p3["player_delta"], 0)
        self.assertEqual(details_p3["rating_delta"], details_p3["player_delta"])

    def test_match_center_get_with_players_and_date_and_pitch(self):
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id

            response = client.get("/match-center?players=1,2,3&pitch=hf&date=2026-10-15")
            self.assertEqual(response.status_code, 200)
            # Check that date is prefilled
            self.assertIn(b'value="2026-10-15"', response.data)
            # Check that selected players checkboxes are checked
            self.assertIn(b'value="1"\n                                checked', response.data)
            self.assertIn(b'value="2"\n                                checked', response.data)
            self.assertIn(b'value="3"\n                                checked', response.data)

    def test_match_center_import_planner_action(self):
        from scripts.planner.database import get_planner_connection, create_event, set_user_rsvp, add_guest_rsvp

        p_conn = get_planner_connection()
        try:
            event_id = create_event(p_conn, "2026-10-21 20:00", "box", title="Wednesday Box Match")
            # Add user RSVP
            set_user_rsvp(p_conn, event_id, self.admin_id, "AdminUser", "attending")
            # Add guest RSVP with a known player name (e.g., Daniel)
            add_guest_rsvp(p_conn, event_id, "Daniel", self.admin_id, 1)
        finally:
            p_conn.close()

        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id

            # Post action import_planner
            response = client.post("/match-center", data={
                "action": "import_planner",
                "planner_event_id": str(event_id),
            })
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"Kader erfolgreich importiert", response.data)
            self.assertIn(b'value="2026-10-21"', response.data)

    def test_match_center_parse_source_match_renders_prefilled_teams(self):
        from unittest.mock import patch
        with patch("web.routes.match_center.parse_match_text") as mock_parse:
            mock_parse.return_value = {
                "kind": "match",
                "match_date": "2026-10-21",
                "players": ["Daniel", "Dennis"],
                "team_a": ["Daniel"],
                "team_b": ["Dennis"],
                "goals_a": 10,
                "goals_b": 5,
            }
            with self.app.test_client() as client:
                with client.session_transaction() as sess:
                    sess["user_id"] = self.admin_id

                response = client.post("/match-center", data={
                    "action": "parse_source",
                    "match_text": "Team A vs Team B",
                })
                self.assertEqual(response.status_code, 200)
                self.assertIn(b"Daniel", response.data)
                self.assertIn(b"Dennis", response.data)

    def test_match_center_ignore_parser_player_action(self):
        from scripts.database.database import get_connection
        from scripts.database.db_players import get_ignored_aliases

        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id

            response = client.post("/match-center", data={
                "action": "ignore_parser_player",
                "target_alias": "UnknownGuestX",
                "parsed_kind": "match",
                "parsed_player": ["Daniel", "UnknownGuestX"],
                "parsed_team_a": "Daniel",
                "parsed_team_b": "UnknownGuestX",
                "parsed_goals_a": "5",
                "parsed_goals_b": "3",
            })
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"Ignored", response.data)

        conn = get_connection()
        try:
            ignored = get_ignored_aliases(conn)
            self.assertIn("unknownguestx", {a.casefold() for a in ignored})
        finally:
            conn.close()

    def test_match_center_parse_match_with_ignored_player_counts_external(self):
        from unittest.mock import patch
        from scripts.database.database import get_connection
        from scripts.database.db_players import add_ignored_alias

        conn = get_connection()
        try:
            add_ignored_alias(conn, "GuestExternal")
            conn.commit()
        finally:
            conn.close()

        with patch("web.routes.match_center.parse_match_text") as mock_parse:
            mock_parse.return_value = {
                "kind": "match",
                "match_date": "2026-10-22",
                "players": ["Daniel", "GuestExternal", "Dennis"],
                "team_a": ["Daniel", "GuestExternal"],
                "team_b": ["Dennis"],
                "goals_a": 7,
                "goals_b": 6,
            }
            with self.app.test_client() as client:
                with client.session_transaction() as sess:
                    sess["user_id"] = self.admin_id

                response = client.post("/match-center", data={
                    "action": "parse_source",
                    "match_text": "Team A vs Team B match",
                })
                self.assertEqual(response.status_code, 200)
                # GuestExternal should not be unmatched because it is ignored
                self.assertNotIn(b"GuestExternal", response.data.split(b"New / Unrecognized Players")[-1] if b"New / Unrecognized Players" in response.data else b"")
                # Hidden external input should have value 1
                self.assertIn(b'id="external-a"\n                value="1"', response.data)

    def test_match_center_save_match_with_external_players(self):
        from scripts.database.database import get_connection
        from scripts.database.db_players import get_ignored_aliases, get_players

        conn = get_connection()
        try:
            players = get_players(conn)
            pids = list(players.keys())[:2]
        finally:
            conn.close()

        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id

            response = client.post("/match-center", data={
                "action": "save",
                "date": "2026-10-23",
                "pitch": "box",
                "team_a": [str(pids[0])],
                "team_b": [str(pids[1])],
                "external_a": "1",
                "external_b": "0",
                "goals_a": "10",
                "goals_b": "8",
            })
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"Saved", response.data)

        conn = get_connection()
        try:
            ignored = get_ignored_aliases(conn)
            self.assertIn("externer spieler 1", {a.casefold() for a in ignored})
        finally:
            conn.close()


    def test_match_center_save_batch_matches(self):
        import json
        from scripts.database.database import get_connection
        from scripts.database.db_players import get_players

        conn = get_connection()
        try:
            players = get_players(conn)
            pids = list(players.keys())[:4]
        finally:
            conn.close()

        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id

            payload = {
                "action": "save_batch",
                "date": "2026-11-15",
                "matches": [
                    {
                        "pitch": "box",
                        "team_a": [pids[0], pids[1]],
                        "team_b": [pids[2], pids[3]],
                        "external_a": 0,
                        "external_b": 0,
                        "goals_a": 10,
                        "goals_b": 7,
                    },
                    {
                        "pitch": "box",
                        "team_a": [pids[2], pids[3]],
                        "team_b": [pids[0], pids[1]],
                        "external_a": 0,
                        "external_b": 0,
                        "goals_a": 9,
                        "goals_b": 10,
                    }
                ]
            }

            response = client.post(
                "/match-center",
                data=json.dumps(payload),
                content_type="application/json",
                headers={"X-Requested-With": "XMLHttpRequest"}
            )
            self.assertEqual(response.status_code, 200)
            data = response.get_json()
            self.assertTrue(data.get("success"))
            self.assertEqual(len(data.get("match_ids", [])), 2)
            self.assertEqual(data.get("next_match_id"), "2026-11-15-3")

        # Verify DB records
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT match_id, date, goals_a, goals_b FROM matches WHERE date = '2026-11-15' ORDER BY match_id")
            rows = cursor.fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0][0], "2026-11-15-1")
            self.assertEqual(rows[0][2], 10)
            self.assertEqual(rows[0][3], 7)
            self.assertEqual(rows[1][0], "2026-11-15-2")
            self.assertEqual(rows[1][2], 9)
            self.assertEqual(rows[1][3], 10)

            # Both matches have match_ratings written
            cursor.execute("SELECT COUNT(*) FROM match_ratings WHERE match_id = '2026-11-15-1'")
            self.assertGreater(cursor.fetchone()[0], 0)
            cursor.execute("SELECT COUNT(*) FROM match_ratings WHERE match_id = '2026-11-15-2'")
            self.assertGreater(cursor.fetchone()[0], 0)
        finally:
            conn.close()

    def test_apply_current_planner_event_in_match_center(self):
        from scripts.planner.database import get_planner_connection, create_event, add_guest_rsvp
        pconn = get_planner_connection()
        try:
            eid = create_event(pconn, event_date="2026-11-20 20:00", pitch="box", max_players=10, title="Test Matchday")
            conn = get_connection()
            try:
                players = get_players(conn)
                p1_name = players[1]["aliases"][0]
                p2_name = players[2]["aliases"][0]
            finally:
                conn.close()

            add_guest_rsvp(pconn, eid, guest_name=p1_name)
            add_guest_rsvp(pconn, eid, guest_name=p2_name)
            add_guest_rsvp(pconn, eid, guest_name="UnknownGuestXYZ")
        finally:
            pconn.close()

        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.user_id

            # GET should show the quick-action button with current planner event
            resp = client.get("/match-center")
            self.assertEqual(resp.status_code, 200)
            html = resp.get_data(as_text=True)
            self.assertIn("Wende aktuellen Spieltag an", html)
            self.assertIn("apply-current-event-btn", html)
            self.assertIn("data-player-ids", html)

            # POST with action=apply_current_planner pre-checks players 1 and 2
            resp_post = client.post("/match-center", data={"action": "apply_current_planner"})
            self.assertEqual(resp_post.status_code, 200)
            html_post = resp_post.get_data(as_text=True)
            self.assertIn('value="1"\n                                checked', html_post)
            self.assertIn('value="2"\n                                checked', html_post)
            self.assertIn("Aktueller Spieltag", html_post)
            self.assertIn("Test Matchday", html_post)
            self.assertIn("Spieler markiert", html_post)
            self.assertIn("selected-planner-player", html_post)

            # Test that cancelled event is ignored even when scheduled earlier
            pconn = get_planner_connection()
            try:
                eid_cancelled = create_event(pconn, event_date="2026-11-19 20:00", pitch="box", max_players=10, title="Cancelled Earlier Matchday")
                pconn.execute("UPDATE events SET status = 'cancelled' WHERE id = ?", (eid_cancelled,))
                pconn.commit()
            finally:
                pconn.close()

            resp_after_cancel = client.get("/match-center")
            self.assertEqual(resp_after_cancel.status_code, 200)
            html_after = resp_after_cancel.get_data(as_text=True)
            # Should still show Test Matchday, not Cancelled Earlier Matchday
            self.assertIn("Test Matchday", html_after)
            self.assertNotIn("Cancelled Earlier Matchday", html_after)

    def test_add_parser_alias_with_custom_name(self):
        """Test that an unrecognized player name can be assigned to an existing player under a customized alias."""
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = self.admin_id

            # Post action=add_parser_alias with customized new_alias and original_alias
            resp = client.post("/match-center", data={
                "action": "add_parser_alias",
                "original_alias": "Thomas (Bernhard +1)",
                "new_alias": "Thomas B.",
                "target_player_id": "1",
                "parsed_kind": "match",
                "parsed_player": ["Thomas (Bernhard +1)", "Player 2"],
            })
            self.assertEqual(resp.status_code, 200)
            html = resp.get_data(as_text=True)
            self.assertIn("Added &#39;Thomas B.&#39; as an alias", html)

            # Verify in DB
            conn = get_connection()
            try:
                from scripts.database.db_players import get_player_aliases
                alias_names = [a["alias"] for a in get_player_aliases(conn, 1)]
                self.assertIn("Thomas B.", alias_names)
                self.assertNotIn("Thomas (Bernhard +1)", alias_names)
            finally:
                conn.close()

    def test_delete_match_with_discovery_ratings_succeeds(self):
        from scripts.database.db_ratings import ensure_player_discovery_ratings_table, save_player_discovery_ratings
        from scripts.matches.match_entry import add_match, delete_match, process_new_matches

        conn = get_connection()
        try:
            pid_new, _ = create_new_player(conn, f"Guest_{int(time.time() * 1000000)}", ["MID"], calibration_level="average")
            mid = add_match(conn, "2026-11-26", "box", [pid_new, 1], [2, 3], 5, 3)
            process_new_matches(conn)
            ensure_player_discovery_ratings_table(conn)
            save_player_discovery_ratings(conn, [(pid_new, mid, "total", 1510.0, 220.0, 0.03)])

            res = delete_match(conn, mid)
            self.assertTrue(res["success"])
            self.assertIsNone(conn.execute("SELECT 1 FROM matches WHERE match_id = ?", (mid,)).fetchone())
            self.assertIsNone(conn.execute("SELECT 1 FROM player_discovery_ratings WHERE match_id = ?", (mid,)).fetchone())
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()




