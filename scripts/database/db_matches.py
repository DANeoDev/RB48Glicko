"""Database operations for match results and participant records."""

from scripts.glicko.glicko2 import TOTAL, HF, BOX


def get_matches(connection):
    cursor = connection.execute("""
        SELECT match_id, date, pitch, players_a, players_b, goals_a, goals_b, is_tournament
        FROM matches
        ORDER BY match_id
    """)

    matches = {}
    for row in cursor:
        matches[row["match_id"]] = {
            "match_id": row["match_id"],
            "date": row["date"],
            "pitch": row["pitch"],
            "players_a": int(row["players_a"]),
            "players_b": int(row["players_b"]),
            "goals_a": int(row["goals_a"]),
            "goals_b": int(row["goals_b"]),
            "is_tournament": bool(row["is_tournament"]),
        }
    return matches


def match_exists(connection, match_id):
    cursor = connection.execute(
        "SELECT 1 FROM matches WHERE match_id = ?",
        (match_id,),
    )
    return cursor.fetchone() is not None


def create_match(
    connection,
    match_id,
    match_date,
    pitch,
    players_a,
    players_b,
    goals_a,
    goals_b,
    is_tournament=False,
):
    connection.execute(
        """
        INSERT INTO matches (
            match_id,
            date,
            pitch,
            players_a,
            players_b,
            goals_a,
            goals_b,
            is_tournament
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            match_id,
            match_date,
            pitch,
            players_a,
            players_b,
            goals_a,
            goals_b,
            1 if is_tournament else 0,
        ),
    )
    connection.commit()


def add_match_player(connection, match_id, player_id, team):
    connection.execute(
        """
        INSERT INTO match_players (match_id, player_id, team)
        VALUES (?, ?, ?)
        """,
        (match_id, player_id, team),
    )
    connection.commit()


def get_match_players(connection, match_id):
    cursor = connection.execute(
        """
        SELECT player_id, team
        FROM match_players
        WHERE match_id = ?
        """,
        (match_id,),
    )
    return [{"player_id": row["player_id"], "team": row["team"]} for row in cursor]


def get_all_match_players(connection):
    """Return a mapping of match_id -> list of {'player_id': ..., 'team': ...} for all matches."""
    cursor = connection.execute(
        """
        SELECT match_id, player_id, team
        FROM match_players
        ORDER BY match_id
        """
    )
    all_players = {}
    for row in cursor:
        mid = row["match_id"]
        if mid not in all_players:
            all_players[mid] = []
        all_players[mid].append({"player_id": row["player_id"], "team": row["team"]})
    return all_players


def get_match_teams(connection, match_id):
    players = get_match_players(connection, match_id)
    team_a = [p["player_id"] for p in players if p["team"] == "a"]
    team_b = [p["player_id"] for p in players if p["team"] == "b"]
    return team_a, team_b


def get_all_match_teams(connection):
    """Return a mapping of match_id -> (team_a, team_b) for all matches in a single query."""
    all_players = get_all_match_players(connection)
    teams = {}
    for match_id, players in all_players.items():
        team_a = [p["player_id"] for p in players if p["team"] == "a"]
        team_b = [p["player_id"] for p in players if p["team"] == "b"]
        teams[match_id] = (team_a, team_b)
    return teams


def get_player_stats(connection):
    cursor = connection.execute("""
        SELECT
            m.match_id,
            m.pitch,
            m.goals_a,
            m.goals_b,
            m.is_tournament,
            mp.player_id,
            mp.team
        FROM matches m
        JOIN match_players mp
            ON m.match_id = mp.match_id
        ORDER BY m.match_id
    """)

    stats = {}
    for row in cursor:
        player_id = row["player_id"]
        pitch = row["pitch"]
        goals_a = row["goals_a"]
        goals_b = row["goals_b"]
        team = row["team"]
        weight = 0.5 if row["is_tournament"] else 1.0

        if player_id not in stats:
            stats[player_id] = {
                TOTAL: {"games": 0, "wins": 0, "draws": 0, "losses": 0},
                BOX: {"games": 0, "wins": 0, "draws": 0, "losses": 0},
                HF: {"games": 0, "wins": 0, "draws": 0, "losses": 0},
            }

        if goals_a == goals_b:
            result = "draw"
        elif (team == "a" and goals_a > goals_b) or (team == "b" and goals_b > goals_a):
            result = "win"
        else:
            result = "loss"

        stats[player_id][TOTAL]["games"] += weight
        stats[player_id][pitch]["games"] += weight

        result_key = "wins" if result == "win" else "draws" if result == "draw" else "losses"
        stats[player_id][TOTAL][result_key] += weight
        stats[player_id][pitch][result_key] += weight

    for player_stats in stats.values():
        for rating_type in (TOTAL, BOX, HF):
            for k in ("games", "wins", "draws", "losses"):
                val = player_stats[rating_type][k]
                player_stats[rating_type][k] = int(val) if float(val).is_integer() else round(float(val), 1)
            games = player_stats[rating_type]["games"]
            wins = player_stats[rating_type]["wins"]
            draws = player_stats[rating_type]["draws"]
            player_stats[rating_type]["win_percent"] = ((wins + 0.5 * draws) / games * 100) if games else 0.0

    return stats


def natural_match_sort_key(match_item):
    """
    Sort key for match items/IDs to correctly handle numeric suffixes (e.g. '2026-09-02-2' vs '2026-09-02-10').
    """
    mid = str(match_item.get("match_id", "") if isinstance(match_item, dict) else match_item)
    parts = mid.rsplit("-", 1)
    if len(parts) == 2 and parts[1].isdigit():
        return (parts[0], int(parts[1]))
    if mid.isdigit():
        return ("", int(mid))
    return (mid, 0)


def get_box_session_matches(connection_or_matches, match_id: str) -> list[dict]:
    """
    If match_id belongs to a Box appointment (pitch == 'box'), return all Box matches on that same date,
    sorted by natural match_id sequence.
    If not a Box match or not found, returns a list containing only the match itself (if found), or [].
    Accepts either an open sqlite3 Connection or a dictionary mapping match_id -> match_dict.
    """
    if isinstance(connection_or_matches, dict):
        match = connection_or_matches.get(match_id)
        if not match:
            return []
        if str(match.get("pitch", "")).lower() != "box":
            return [match]
        m_date = match.get("date")
        box_matches = [
            m for m in connection_or_matches.values()
            if m.get("date") == m_date and str(m.get("pitch", "")).lower() == "box"
        ]
        return sorted(box_matches, key=natural_match_sort_key)
    else:
        row = connection_or_matches.execute(
            "SELECT match_id, date, pitch FROM matches WHERE match_id = ?",
            (str(match_id),)
        ).fetchone()
        if not row:
            return []
        if str(row["pitch"]).lower() != "box":
            return [{"match_id": row["match_id"], "date": row["date"], "pitch": row["pitch"]}]
        m_date = row["date"]
        rows = connection_or_matches.execute(
            "SELECT match_id, date, pitch FROM matches WHERE date = ? AND LOWER(pitch) = 'box'",
            (m_date,)
        ).fetchall()
        result = [{"match_id": r["match_id"], "date": r["date"], "pitch": r["pitch"]} for r in rows]
        return sorted(result, key=natural_match_sort_key)


def get_canonical_mvp_match_id(connection_or_matches, match_id: str) -> str:
    """
    For Box matches, all games on the same date belong to a single unified evening appointment.
    Returns the last match_id on that date as the canonical election ID.
    For non-Box matches (e.g. HF) or unrecorded matches, returns match_id itself.
    """
    box_matches = get_box_session_matches(connection_or_matches, match_id)
    if box_matches:
        sorted_box = sorted(box_matches, key=natural_match_sort_key)
        return str(sorted_box[-1]["match_id"])
    return str(match_id)


def get_box_session_participants(connection, match_ids: list[str]) -> set[int]:
    """
    Return the set of all unique player_ids that participated in any of the specified match_ids.
    """
    if not match_ids:
        return set()
    placeholders = ",".join("?" for _ in match_ids)
    rows = connection.execute(
        f"SELECT DISTINCT player_id FROM match_players WHERE match_id IN ({placeholders})",
        [str(m) for m in match_ids]
    ).fetchall()
    return {int(r["player_id"]) for r in rows}

