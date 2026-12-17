"""Sliding-window player statistics and soft-reset Glicko-2 form ratings."""

from __future__ import annotations

from collections import defaultdict

from scripts.glicko.glicko2 import BOX, DEFAULT_RATING, DEFAULT_RD, DEFAULT_SIGMA, HF, TOTAL, Glicko2, Rating
from scripts.glicko.glicko2_calculator import calculate_team_rating, calculate_teammates_rd


def _fmt_stat_num(val: float) -> int | float:
    return int(val) if float(val).is_integer() else round(float(val), 1)


def _load_matches_and_hist_ratings(connection) -> tuple[list[dict], dict[str, dict[int, dict[str, Rating]]]]:
    """Load chronologically ordered matches and historical match_ratings snapshots."""
    rows = connection.execute("""
        SELECT m.match_id, m.date, LOWER(m.pitch) AS pitch,
               m.players_a, m.players_b, m.goals_a, m.goals_b, m.is_tournament,
               mp.player_id, mp.team
        FROM matches m
        JOIN match_players mp ON m.match_id = mp.match_id
        ORDER BY m.date ASC, m.match_id ASC
    """).fetchall()

    matches_by_id: dict[str, dict] = {}
    for r in rows:
        mid = r["match_id"]
        if mid not in matches_by_id:
            matches_by_id[mid] = {
                "match_id": mid,
                "date": r["date"],
                "pitch": r["pitch"] if r["pitch"] in ("box", "hf") else "box",
                "players_a": int(r["players_a"] or 0),
                "players_b": int(r["players_b"] or 0),
                "goals_a": int(r["goals_a"] or 0),
                "goals_b": int(r["goals_b"] or 0),
                "is_tournament": bool(r["is_tournament"]),
                "team_a": [],
                "team_b": [],
            }
        if r["team"] == "a":
            matches_by_id[mid]["team_a"].append(int(r["player_id"]))
        else:
            matches_by_id[mid]["team_b"].append(int(r["player_id"]))

    mr_rows = connection.execute("""
        SELECT match_id, player_id, rating_type, rating, rd, sigma
        FROM match_ratings
    """).fetchall()

    hist_ratings: dict[str, dict[int, dict[str, Rating]]] = {}
    for mr in mr_rows:
        mid = mr["match_id"]
        pid = int(mr["player_id"])
        rt = str(mr["rating_type"] or TOTAL).lower()
        hist_ratings.setdefault(mid, {}).setdefault(pid, {})[rt] = Rating(
            float(mr["rating"]),
            float(mr["rd"]) if mr["rd"] is not None else DEFAULT_RD,
            float(mr["sigma"]) if mr["sigma"] is not None else DEFAULT_SIGMA,
        )

    ordered_matches = sorted(matches_by_id.values(), key=lambda m: (m["date"], m["match_id"]))
    return ordered_matches, hist_ratings


def _slice_weighted_window(full_list: list[dict], window: int) -> list[dict]:
    """Slice most recent matches up to cumulative weight `window` (tournament=0.5)."""
    win_list_rev = []
    acc_weight = 0.0
    for m in reversed(full_list):
        mw = 0.5 if m["is_tournament"] else 1.0
        if acc_weight + mw > window + 1e-9:
            break
        win_list_rev.append(m)
        acc_weight += mw
    return list(reversed(win_list_rev))


def _replay_player_window(
    engine: Glicko2,
    pid: int,
    rtype: str,
    full_list: list[dict],
    win_list: list[dict],
    hist_ratings: dict[str, dict[int, dict[str, Rating]]],
    soft_reset_alpha: float,
) -> Rating:
    """Replay a player's sliding-window matches with soft reset against historical opponent ratings."""
    if not win_list:
        return Rating(DEFAULT_RATING, DEFAULT_RD, DEFAULT_SIGMA)

    first_mid = win_list[0]["match_id"]
    entry_r = hist_ratings.get(first_mid, {}).get(pid, {}).get(rtype)
    if entry_r is None:
        entry_r = Rating(DEFAULT_RATING, DEFAULT_RD, DEFAULT_SIGMA)
    if len(full_list) > len(win_list):
        r_start = DEFAULT_RATING + (1.0 - soft_reset_alpha) * (entry_r.rating - DEFAULT_RATING)
        rd_start = min(DEFAULT_RD, entry_r.rd + soft_reset_alpha * (DEFAULT_RD - entry_r.rd))
        curr_r = Rating(r_start, rd_start, entry_r.sigma)
    else:
        curr_r = Rating(entry_r.rating, entry_r.rd, entry_r.sigma)

    by_date: dict[str, list[dict]] = defaultdict(list)
    for m in win_list:
        by_date[m["date"]].append(m)

    for d_str in sorted(by_date.keys()):
        session_tuples = []
        for m in by_date[d_str]:
            mid = m["match_id"]
            is_a = pid in m["team_a"]
            own_ids = m["team_a"] if is_a else m["team_b"]
            opp_ids = m["team_b"] if is_a else m["team_a"]
            own_tot = m["players_a"] if is_a else m["players_b"]
            opp_tot = m["players_b"] if is_a else m["players_a"]
            ga, gb = m["goals_a"], m["goals_b"]
            score = 0.5 if ga == gb else (1.0 if ((is_a and ga > gb) or (not is_a and gb > ga)) else 0.0)

            m_hist = hist_ratings.get(mid, {})
            sim_ratings = {}
            for p in own_ids + opp_ids:
                if p == pid:
                    sim_ratings[p] = {rtype: curr_r}
                else:
                    pr = m_hist.get(p, {}).get(rtype) or Rating(DEFAULT_RATING, DEFAULT_RD, DEFAULT_SIGMA)
                    sim_ratings[p] = {rtype: pr}

            own_team_r = calculate_team_rating(own_ids, own_tot, sim_ratings, rtype)
            opp_team_r = calculate_team_rating(opp_ids, opp_tot, sim_ratings, rtype)
            tm_rd = calculate_teammates_rd(pid, own_ids, own_tot, sim_ratings, rtype)
            m_weight = 0.5 if m["is_tournament"] else 1.0
            session_tuples.append((own_team_r, opp_team_r, score, tm_rd, own_tot, mid, m_weight))

        curr_r = engine.update_player_session(curr_r, session_tuples)

    return curr_r


def compute_sliding_window_leaderboard(
    connection,
    players: dict,
    windows: tuple[int, ...] = (10, 15, 25, 50),
    glicko_windows: tuple[int, ...] = (15, 25),
    soft_reset_alpha: float = 0.67,
) -> dict[str, dict]:
    """Compute per-player last-X-games W/D/L stats and soft-reset Glicko-2 form ratings."""
    ordered_matches, hist_ratings = _load_matches_and_hist_ratings(connection)

    # Chronological match lists per (player_id, rtype)
    player_histories: dict[int, dict[str, list[dict]]] = {
        pid: {TOTAL: [], BOX: [], HF: []} for pid in players
    }
    for m in ordered_matches:
        for pid in m["team_a"] + m["team_b"]:
            if pid not in player_histories:
                player_histories[pid] = {TOTAL: [], BOX: [], HF: []}
            player_histories[pid][TOTAL].append(m)
            player_histories[pid][m["pitch"]].append(m)

    engine = Glicko2()
    glicko_set = set(glicko_windows)
    result: dict[str, dict] = {}

    for w in windows:
        w_key = str(w)
        w_map: dict[int, dict] = {}
        compute_glicko = w in glicko_set

        for pid, rtypes_map in player_histories.items():
            p_entry: dict[str, dict] = {}
            for rtype in (TOTAL, BOX, HF):
                full_list = rtypes_map[rtype]
                win_list = _slice_weighted_window(full_list, w)
                games = wins = draws = losses = 0.0
                for m in win_list:
                    weight = 0.5 if m["is_tournament"] else 1.0
                    is_a = pid in m["team_a"]
                    ga, gb = m["goals_a"], m["goals_b"]
                    games += weight
                    if ga == gb:
                        draws += weight
                    elif (is_a and ga > gb) or (not is_a and gb > ga):
                        wins += weight
                    else:
                        losses += weight

                win_percent = ((wins + 0.5 * draws) / games * 100.0) if games > 0 else 0.0
                stat_obj: dict[str, float | int] = {
                    "games": _fmt_stat_num(games),
                    "wins": _fmt_stat_num(wins),
                    "draws": _fmt_stat_num(draws),
                    "losses": _fmt_stat_num(losses),
                    "win_percent": round(win_percent, 2),
                }

                if compute_glicko:
                    curr_r = _replay_player_window(
                        engine, pid, rtype, full_list, win_list, hist_ratings, soft_reset_alpha
                    )
                    stat_obj["rating"] = round(curr_r.rating, 2)
                    stat_obj["rd"] = round(curr_r.rd, 2)
                    stat_obj["conservative"] = round(curr_r.rating - 3.0 * curr_r.rd, 2)

                p_entry[rtype] = stat_obj
            w_map[pid] = p_entry
        result[w_key] = w_map

    return result


def compute_historical_sliding_window_match_ratings(
    connection,
    window: int = 15,
    soft_reset_alpha: float = 0.67,
) -> dict[str, dict[int, dict[str, Rating]]]:
    """Compute pre-match sliding-window Rating snapshots for every historical match."""
    ordered_matches, hist_ratings = _load_matches_and_hist_ratings(connection)
    engine = Glicko2()
    player_histories: dict[int, dict[str, list[dict]]] = {}
    result: dict[str, dict[int, dict[str, Rating]]] = {}

    by_date: dict[str, list[dict]] = defaultdict(list)
    for m in ordered_matches:
        by_date[m["date"]].append(m)

    for d_str in sorted(by_date.keys()):
        day_matches = by_date[d_str]
        # Pre-session ratings shared across all matches on `d_str`
        day_cache: dict[tuple[int, str], Rating] = {}
        for m in day_matches:
            mid = m["match_id"]
            m_entry: dict[int, dict[str, Rating]] = {}
            for pid in m["team_a"] + m["team_b"]:
                p_hist = player_histories.get(pid)
                p_ratings: dict[str, Rating] = {}
                for rtype in (TOTAL, m["pitch"]):
                    key = (pid, rtype)
                    if key not in day_cache:
                        full_list = p_hist[rtype] if p_hist else []
                        win_list = _slice_weighted_window(full_list, window)
                        day_cache[key] = _replay_player_window(
                            engine, pid, rtype, full_list, win_list, hist_ratings, soft_reset_alpha
                        )
                    r_obj = day_cache[key]
                    p_ratings[rtype] = {
                        "rating": r_obj.rating,
                        "rd": r_obj.rd,
                        "sigma": r_obj.sigma,
                    }
                m_entry[pid] = p_ratings
            result[mid] = m_entry

        # Append day's matches after computing pre-session ratings
        for m in day_matches:
            for pid in m["team_a"] + m["team_b"]:
                if pid not in player_histories:
                    player_histories[pid] = {TOTAL: [], BOX: [], HF: []}
                player_histories[pid][TOTAL].append(m)
                player_histories[pid][m["pitch"]].append(m)

    return result
