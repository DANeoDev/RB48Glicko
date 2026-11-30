from datetime import datetime
import itertools
import math
import random

from scripts.database.database import get_connection
from scripts.database.db_ratings import get_calibrations
from scripts.glicko.glicko2 import (
    Rating,
    DEFAULT_RATING,
    DEFAULT_RD,
    DEFAULT_SIGMA,
)
from scripts.glicko.glicko2_calculator import calculate_team_rating


POSITION_GROUPS = {
    "gk": {"gk", "goalkeeper", "torwart", "keeper"},
    "def": {"def", "defender", "defence", "defense", "abwehr"},
    "mid": {"mid", "midfielder", "mittelfeld"},
    "att": {"att", "attacker", "forward", "stürmer", "sturm"},
}


def _normalized_positions(player, include_gk=False):
    positions = set()
    for position in player.get("positions", []):
        value = position.rstrip("*").strip().lower()
        for group, names in POSITION_GROUPS.items():
            if group == "gk" and not include_gk:
                continue
            if value in names:
                positions.add(group)
    return positions


def _active_position_groups(include_gk=False):
    return ("gk", "def", "mid", "att") if include_gk else ("def", "mid", "att")


def _load_calibrations():
    """Load calibration ratings for players without current Glicko ratings."""
    connection = get_connection()
    try:
        return get_calibrations(connection)
    finally:
        connection.close()


def _rating_objects(ratings, player_ids, rating_type, calibrations=None):
    """Build rating objects for the matchmaker with sensible fallbacks.

    A player may exist in the database without a current Glicko rating, for
    example immediately after being created. In that case the matchmaker uses
    the player's calibration. If no calibration exists either, it falls back
    to the standard Glicko starting values.
    """
    calibrations = calibrations or {}
    converted = {}

    for player_id in player_ids:
        rating_data = ratings.get(player_id, {}).get(rating_type)
        if rating_data is None:
            rating_data = calibrations.get(
                player_id,
                {
                    "rating": DEFAULT_RATING,
                    "rd": DEFAULT_RD,
                    "sigma": DEFAULT_SIGMA,
                },
            )

        converted[player_id] = {
            rating_type: Rating(
                rating_data["rating"],
                rating_data["rd"],
                rating_data["sigma"],
            )
        }

    return converted


def _position_penalty(team_a, team_b, players, include_gk=False):
    penalty = 0
    for group in _active_position_groups(include_gk=include_gk):
        a_capable = sum(group in _normalized_positions(players[p], include_gk=include_gk) for p in team_a)
        b_capable = sum(group in _normalized_positions(players[p], include_gk=include_gk) for p in team_b)
        penalty += abs(a_capable - b_capable)

    if include_gk:
        # Two GK-capable players should never end up on the same team.
        gks = [p for p in team_a + team_b if "gk" in _normalized_positions(players[p], include_gk=True)]
        if len(gks) >= 2:
            a_gks = sum(p in team_a for p in gks)
            b_gks = len(gks) - a_gks
            if a_gks == 0 or b_gks == 0:
                penalty += 100

    return penalty


def _hf_target_counts(outfield_count):
    scale = outfield_count / 7.0
    return {
        "def": 3.0 * scale,
        "mid": 3.0 * scale,
        "att": 1.0 * scale,
    }


def _assign_hf_positions(team, players, include_gk=False):
    """Assign outfield players toward a 3-3-1 Halbfeld formation."""
    assigned = {}
    counts = {"def": 0, "mid": 0, "att": 0}
    outfield = []

    for pid in team:
        capable = _normalized_positions(players[pid], include_gk=include_gk)
        if include_gk and "gk" in capable:
            assigned[pid] = "GK"
        else:
            outfield.append(pid)

    capable_players = []
    for pid in outfield:
        cap = [g for g in ("def", "mid", "att") if g in _normalized_positions(players[pid], include_gk=False)]
        if not cap:
            assigned[pid] = "Any"
        else:
            capable_players.append((pid, cap))

    if not capable_players:
        return assigned, counts

    target = _hf_target_counts(len(capable_players))
    capable_players.sort(key=lambda item: (len(item[1]), item[0]))
    assigned_group = {}

    for pid, cap in capable_players:
        best_g = max(cap, key=lambda g: target[g] - counts[g])
        assigned_group[pid] = best_g
        counts[best_g] += 1

    for _ in range(2):
        improved = False
        for pid, cap in capable_players:
            if len(cap) < 2:
                continue
            curr_g = assigned_group[pid]
            curr_err = sum((counts[g] - target[g]) ** 2 for g in ("def", "mid", "att"))
            best_alt = curr_g
            best_err = curr_err
            for alt_g in cap:
                if alt_g == curr_g:
                    continue
                counts[curr_g] -= 1
                counts[alt_g] += 1
                new_err = sum((counts[g] - target[g]) ** 2 for g in ("def", "mid", "att"))
                if new_err < best_err - 1e-9:
                    best_err = new_err
                    best_alt = alt_g
                counts[alt_g] -= 1
                counts[curr_g] += 1
            if best_alt != curr_g:
                counts[curr_g] -= 1
                counts[best_alt] += 1
                assigned_group[pid] = best_alt
                improved = True
        if not improved:
            break

    for pid, g in assigned_group.items():
        assigned[pid] = g.upper()

    return assigned, counts


def _hf_formation_penalty(teams, players, include_gk=False):
    """Score how close teams are to 3-3-1 (and balanced deviations like 4-3-1 / 3-4-1 / 3-3-2)."""
    team_counts = []
    fit_err = 0.0
    for team in teams:
        _, counts = _assign_hf_positions(team, players, include_gk=include_gk)
        total_outfield = counts["def"] + counts["mid"] + counts["att"]
        if total_outfield > 0:
            target = _hf_target_counts(total_outfield)
            fit_err += sum((counts[g] - target[g]) ** 2 for g in ("def", "mid", "att"))
        team_counts.append(counts)

    balance_err = 0.0
    if len(team_counts) >= 2:
        for g in ("def", "mid", "att"):
            vals = [c[g] for c in team_counts]
            balance_err += (max(vals) - min(vals)) ** 2

    return fit_err + 0.8 * balance_err


def _considered_positions(team, players, pitch="box", include_gk=False):
    """Assign a display-only position based on the team's composition."""
    if pitch == "hf":
        assigned, _ = _assign_hf_positions(team, players, include_gk=include_gk)
        return assigned

    assigned = {}
    groups = _active_position_groups(include_gk=include_gk)
    counts = {group: 0 for group in groups}

    for group in groups:
        capable = [p for p in team if p not in assigned and group in _normalized_positions(players[p], include_gk=include_gk)]
        if group == "gk":
            for player_id in capable:
                assigned[player_id] = "GK"
                counts[group] += 1
        elif len(capable) == 1:
            assigned[capable[0]] = group.upper()
            counts[group] += 1

    for player_id in team:
        if player_id in assigned:
            continue
        capable = _normalized_positions(players[player_id], include_gk=include_gk)
        if not capable:
            assigned[player_id] = "Any"
            continue
        group = min(capable, key=lambda g: counts[g])
        assigned[player_id] = group.upper()
        counts[group] += 1

    return assigned


def _team_rating(team, ratings, rating_type, calibrations=None):
    if calibrations is None:
        calibrations = _load_calibrations()
    rating_objects = _rating_objects(ratings, team, rating_type, calibrations)
    return calculate_team_rating(
        team,
        len(team),
        rating_objects,
        rating_type
    )


def _team_label(index):
    return f"Team {chr(65 + index)}" if index < 26 else f"Team {index + 1}"


def _multi_position_penalty(teams, players, include_gk=False):
    if len(teams) == 2:
        return _position_penalty(teams[0], teams[1], players, include_gk=include_gk)
    penalty = 0
    for group in _active_position_groups(include_gk=include_gk):
        counts = [sum(group in _normalized_positions(players[p], include_gk=include_gk) for p in team) for team in teams]
        penalty += max(counts) - min(counts)

    if include_gk:
        gk_counts = [sum("gk" in _normalized_positions(players[p], include_gk=True) for p in team) for team in teams]
        if sum(gk_counts) >= 2 and min(gk_counts) == 0 and max(gk_counts) >= 2:
            penalty += 100 * sum(max(0, c - 1) for c in gk_counts)
    return penalty


def _team_rating_std(team, rating_objs, rating_type):
    if len(team) <= 1:
        return 0.0
    vals = [rating_objs[pid][rating_type].rating for pid in team]
    mean_val = sum(vals) / len(vals)
    return math.sqrt(sum((v - mean_val) ** 2 for v in vals) / len(vals))


def _load_pair_familiarity(player_ids, connection=None, half_life_days=60.0):
    """Compute time-decayed relative familiarity in [0, 1) for same-team player pairs."""
    player_set = set(player_ids)
    if len(player_set) < 2:
        return {}

    close_conn = False
    if connection is None:
        connection = get_connection()
        close_conn = True

    try:
        rows = connection.execute("""
            SELECT m.match_id, m.date, mp.player_id, mp.team
            FROM matches m
            JOIN match_players mp ON m.match_id = mp.match_id
            ORDER BY m.date ASC, m.match_id ASC
        """).fetchall()
    finally:
        if close_conn:
            connection.close()

    if not rows:
        return {}

    matches_by_id = {}
    parsed_dates = []
    for r in rows:
        mid = r["match_id"]
        m_date_str = r["date"]
        if mid not in matches_by_id:
            try:
                m_dt = datetime.strptime(str(m_date_str)[:10], "%Y-%m-%d")
            except (ValueError, TypeError):
                m_dt = None
            if m_dt is not None:
                parsed_dates.append(m_dt)
            matches_by_id[mid] = {"dt": m_dt, "a": [], "b": []}
        pid = r["player_id"]
        if pid in player_set:
            team_key = "a" if r["team"] == "a" else "b"
            matches_by_id[mid][team_key].append(pid)

    ref_date = max(parsed_dates) if parsed_dates else datetime.now()
    player_weights = {}
    pair_weights = {}

    for mdata in matches_by_id.values():
        if not mdata["a"] and not mdata["b"]:
            continue
        m_dt = mdata["dt"]
        days_ago = max(0, (ref_date - m_dt).days) if m_dt is not None else 0
        weight = 0.5 ** (days_ago / half_life_days) if half_life_days > 0 else 1.0

        for team_key in ("a", "b"):
            t_pids = mdata[team_key]
            for pid in t_pids:
                player_weights[pid] = player_weights.get(pid, 0.0) + weight
            for i in range(len(t_pids)):
                p1 = t_pids[i]
                for j in range(i + 1, len(t_pids)):
                    p2 = t_pids[j]
                    pair_key = (p1, p2) if p1 < p2 else (p2, p1)
                    pair_weights[pair_key] = pair_weights.get(pair_key, 0.0) + weight

    familiarity = {}
    for (p1, p2), pw in pair_weights.items():
        denom = min(player_weights.get(p1, 0.0), player_weights.get(p2, 0.0)) + 3.0
        familiarity[(p1, p2)] = pw / denom
    return familiarity


def _teams_pair_familiarity(teams, pair_familiarity):
    if not pair_familiarity:
        return 0.0
    total_fam = 0.0
    pair_count = 0
    for team in teams:
        for i in range(len(team)):
            p1 = team[i]
            for j in range(i + 1, len(team)):
                p2 = team[j]
                key = (p1, p2) if p1 < p2 else (p2, p1)
                total_fam += pair_familiarity.get(key, 0.0)
                pair_count += 1
    return (total_fam / pair_count) if pair_count else 0.0


def _score(team_a, team_b, ratings, players, rating_type, calibrations=None):
    rating_a = _team_rating(team_a, ratings, rating_type, calibrations)
    rating_b = _team_rating(team_b, ratings, rating_type, calibrations)
    rating_difference = abs(rating_a.rating - rating_b.rating)
    position_penalty = _position_penalty(team_a, team_b, players)
    score = rating_difference + position_penalty * 12
    return score, rating_a, rating_b


def _evaluate_candidate(
    teams,
    rating_objs,
    players,
    rating_type,
    pair_familiarity=None,
    rotate_pairs=False,
    pitch="box",
    include_gk=False,
):
    team_ratings = [
        calculate_team_rating(team, len(team), rating_objs, rating_type)
        for team in teams
    ]
    rating_vals = [r.rating for r in team_ratings]
    rd_vals = [r.rd for r in team_ratings]
    std_vals = [_team_rating_std(team, rating_objs, rating_type) for team in teams]

    rating_diff = max(rating_vals) - min(rating_vals)
    rd_diff = max(rd_vals) - min(rd_vals)
    std_diff = max(std_vals) - min(std_vals)
    pos_pen = _multi_position_penalty(teams, players, include_gk=include_gk)
    base_score = rating_diff + pos_pen * 12

    fam = _teams_pair_familiarity(teams, pair_familiarity) if rotate_pairs else 0.0
    hf_pen = _hf_formation_penalty(teams, players, include_gk=include_gk) if pitch == "hf" else 0.0
    tertiary_score = (
        0.25 * std_diff
        + 0.15 * rd_diff
        + (fam * 40.0 if rotate_pairs else 0.0)
        + (hf_pen * 3.0 if pitch == "hf" else 0.0)
    )
    pairwise_spread = sum(
        abs(rating_vals[i] - rating_vals[j])
        for i in range(len(rating_vals))
        for j in range(i + 1, len(rating_vals))
    )
    return {
        "base_score": base_score,
        "tertiary_score": tertiary_score,
        "pairwise_spread": pairwise_spread,
        "rating_diff": rating_diff,
        "std_diff": std_diff,
        "rd_diff": rd_diff,
        "pos_pen": pos_pen,
        "hf_pen": hf_pen,
        "fam": fam,
        "teams": teams,
        "ratings": team_ratings,
    }


def _balanced_team_sizes(n, k):
    base, rem = divmod(n, k)
    return [base + (1 if i < rem else 0) for i in range(k)]


def _generate_multi_team_candidates(
    shuffled,
    num_teams,
    rating_objs,
    players,
    rating_type,
    randomizer,
    pair_familiarity=None,
    rotate_pairs=False,
    pitch="box",
    include_gk=False,
):
    n = len(shuffled)
    sizes = _balanced_team_sizes(n, num_teams)
    candidates = []
    seen = set()

    if num_teams == 3 and n <= 12:
        s0, s1, s2 = sizes
        for t0_tuple in itertools.combinations(shuffled, s0):
            t0 = list(t0_tuple)
            rem1 = [p for p in shuffled if p not in t0_tuple]
            for t1_tuple in itertools.combinations(rem1, s1):
                t1 = list(t1_tuple)
                t2 = [p for p in rem1 if p not in t1_tuple]
                if s0 == s1 and min(t0) > min(t1):
                    continue
                if s1 == s2 and min(t1) > min(t2):
                    continue
                if s0 == s2 and min(t0) > min(t2):
                    continue
                teams = [t0, t1, t2]
                key = frozenset(frozenset(t) for t in teams)
                if key in seen:
                    continue
                seen.add(key)
                candidates.append(
                    _evaluate_candidate(
                        teams,
                        rating_objs,
                        players,
                        rating_type,
                        pair_familiarity,
                        rotate_pairs,
                        pitch=pitch,
                        include_gk=include_gk,
                    )
                )
        return candidates

    restarts = 100
    for _ in range(restarts):
        work = shuffled[:]
        randomizer.shuffle(work)
        teams = []
        idx = 0
        for sz in sizes:
            teams.append(work[idx:idx + sz])
            idx += sz

        curr = _evaluate_candidate(
            teams,
            rating_objs,
            players,
            rating_type,
            pair_familiarity,
            rotate_pairs,
            pitch=pitch,
            include_gk=include_gk,
        )

        # Hill-climbing 2-player swaps across teams
        for _ in range(30):
            best_move = None
            best_val = (curr["base_score"] + 0.02 * curr["tertiary_score"], curr["pairwise_spread"])
            for ti in range(num_teams):
                for tj in range(ti + 1, num_teams):
                    for pi in range(len(teams[ti])):
                        for pj in range(len(teams[tj])):
                            teams[ti][pi], teams[tj][pj] = teams[tj][pj], teams[ti][pi]
                            cand = _evaluate_candidate(
                                teams,
                                rating_objs,
                                players,
                                rating_type,
                                pair_familiarity,
                                rotate_pairs,
                                pitch=pitch,
                                include_gk=include_gk,
                            )
                            cand_val = (cand["base_score"] + 0.02 * cand["tertiary_score"], cand["pairwise_spread"])
                            if cand_val < best_val:
                                best_val = cand_val
                                best_move = (ti, tj, pi, pj, cand)
                            teams[ti][pi], teams[tj][pj] = teams[tj][pj], teams[ti][pi]
            if best_move is None:
                break
            ti, tj, pi, pj, cand = best_move
            teams[ti][pi], teams[tj][pj] = teams[tj][pj], teams[ti][pi]
            curr = cand

        key = frozenset(frozenset(t) for t in teams)
        if key not in seen:
            seen.add(key)
            curr["teams"] = [t[:] for t in teams]
            candidates.append(curr)

    return candidates


def generate_match(
    team_player_ids,
    players,
    ratings,
    rating_type,
    seed=None,
    calibrations=None,
    num_teams=2,
    rotate_pairs=False,
    pair_familiarity=None,
    connection=None,
    pitch="box",
    include_gk=False,
):
    pitch = (pitch or "box").strip().lower()
    if pitch not in ("box", "hf"):
        pitch = "box"
    include_gk = bool(include_gk)

    team_player_ids = list(dict.fromkeys(team_player_ids))
    try:
        num_teams = int(num_teams or 2)
    except (TypeError, ValueError):
        num_teams = 2
    num_teams = max(2, num_teams)

    if len(team_player_ids) < num_teams:
        return None

    if calibrations is None:
        calibrations = _load_calibrations()

    rating_objs = _rating_objects(ratings, team_player_ids, rating_type, calibrations)
    if rotate_pairs and pair_familiarity is None:
        pair_familiarity = _load_pair_familiarity(team_player_ids, connection=connection)

    randomizer = random.Random(seed)
    shuffled = team_player_ids[:]
    randomizer.shuffle(shuffled)

    if num_teams == 2:
        target_size = len(shuffled) // 2
        sizes = {target_size}
        if len(shuffled) % 2:
            sizes.add(target_size + 1)

        candidates = []
        n = len(shuffled)

        if n <= 20:
            for size in sizes:
                for team_a_tuple in itertools.combinations(shuffled, size):
                    team_a = list(team_a_tuple)
                    team_b = [p for p in shuffled if p not in team_a]
                    if size == n - size and min(team_a) > min(team_b):
                        continue
                    candidates.append(
                        _evaluate_candidate(
                            [team_a, team_b],
                            rating_objs,
                            players,
                            rating_type,
                            pair_familiarity,
                            rotate_pairs,
                            pitch=pitch,
                            include_gk=include_gk,
                        )
                    )
        else:
            seen = set()
            for _ in range(20000):
                randomizer.shuffle(shuffled)
                size = target_size + (1 if n % 2 and randomizer.random() < 0.5 else 0)
                team_a = shuffled[:size]
                team_b = shuffled[size:]
                key = frozenset(team_a)
                if key in seen:
                    continue
                seen.add(key)
                candidates.append(
                    _evaluate_candidate(
                        [team_a[:], team_b[:]],
                        rating_objs,
                        players,
                        rating_type,
                        pair_familiarity,
                        rotate_pairs,
                        pitch=pitch,
                        include_gk=include_gk,
                    )
                )
    else:
        candidates = _generate_multi_team_candidates(
            shuffled,
            num_teams,
            rating_objs,
            players,
            rating_type,
            randomizer,
            pair_familiarity=pair_familiarity,
            rotate_pairs=rotate_pairs,
            pitch=pitch,
            include_gk=include_gk,
        )

    if not candidates:
        return None

    best_base = min(c["base_score"] for c in candidates)
    tolerance = 5.0
    candidates.sort(
        key=lambda c: (
            (0, c["tertiary_score"], c["base_score"], c["pairwise_spread"])
            if c["base_score"] <= best_base + tolerance
            else (1, c["base_score"], c["tertiary_score"], c["pairwise_spread"])
        )
    )

    eligible = [c for c in candidates if c["base_score"] <= best_base + tolerance]
    pool_size = min(5 if rotate_pairs else 12, len(eligible))
    choice = randomizer.choice(eligible[:pool_size])
    chosen_teams = choice["teams"]
    chosen_ratings = choice["ratings"]

    teams_payload = []
    for idx, team_pids in enumerate(chosen_teams):
        randomizer.shuffle(team_pids)
        teams_payload.append({
            "label": _team_label(idx),
            "players": team_pids,
            "rating": chosen_ratings[idx],
            "rating_std": _team_rating_std(team_pids, rating_objs, rating_type),
            "considered_positions": _considered_positions(team_pids, players, pitch=pitch, include_gk=include_gk),
        })

    res = {
        "num_teams": num_teams,
        "teams": teams_payload,
        "rating_difference": choice["rating_diff"],
        "rating_std_difference": choice["std_diff"],
        "rd_difference": choice["rd_diff"],
        "pair_familiarity": choice["fam"],
        "rotate_pairs": bool(rotate_pairs),
        "pitch": pitch,
        "include_gk": include_gk,
        "formation_penalty": choice["hf_pen"],
        "position_penalty": choice["pos_pen"],
    }
    if len(teams_payload) >= 2:
        res["team_a"] = teams_payload[0]["players"]
        res["team_b"] = teams_payload[1]["players"]
        res["rating_a"] = teams_payload[0]["rating"]
        res["rating_b"] = teams_payload[1]["rating"]
        res["considered_positions_a"] = teams_payload[0]["considered_positions"]
        res["considered_positions_b"] = teams_payload[1]["considered_positions"]
    return res
