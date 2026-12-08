"""Lineup locking and community vs. Glicko-2 match betting helpers."""

from __future__ import annotations

from datetime import datetime
import json

from scripts.glicko.glicko2 import expected_score
from scripts.glicko.glicko2_calculator import calculate_team_rating
from scripts.utils.timezone import COLOGNE_TZ, get_cologne_now, get_cologne_timestamp_str


def parse_kickoff_datetime(kickoff_str: str) -> datetime:
    """Parse a kickoff timestamp (YYYY-MM-DD HH:MM or YYYY-MM-DDTHH:MM or YYYY-MM-DD) in Europe/Berlin."""
    raw = str(kickoff_str or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(raw[:19] if fmt.endswith("%S") else raw[:16] if fmt.endswith("%M") else raw[:10], fmt)
            if fmt == "%Y-%m-%d":
                dt = dt.replace(hour=20, minute=0, second=0)
            return dt.replace(tzinfo=COLOGNE_TZ)
        except ValueError:
            continue
    return get_cologne_now()


def is_lineup_betting_open(kickoff_str: str, now_dt: datetime | None = None) -> bool:
    """Return True if current time is strictly before kickoff."""
    if now_dt is None:
        now_dt = get_cologne_now()
    elif now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=COLOGNE_TZ)
    return now_dt < parse_kickoff_datetime(kickoff_str)


def compute_glicko_forecast(teams_payload: list[dict], rating_objs: dict, rating_type: str) -> dict:
    """Compute Glicko-2 pre-match win probabilities for 2 teams or tournament rankings for 3+ teams."""
    if not teams_payload or len(teams_payload) < 2:
        return {}

    team_stats = []
    for t in teams_payload:
        pids = [int(p) for p in t.get("players", [])]
        if pids:
            tr = calculate_team_rating(pids, len(pids), rating_objs, rating_type)
            r_val, rd_val = float(tr.rating), float(tr.rd)
        else:
            r_val, rd_val = 1500.0, 200.0
        team_stats.append({
            "label": t.get("label", "Team"),
            "size": max(1, len(pids)),
            "rating": r_val,
            "rd": rd_val,
        })

    if len(team_stats) == 2:
        a, b = team_stats[0], team_stats[1]
        s_a = expected_score(a["rating"], b["rating"], b["rd"], team_size=a["size"])
        s_b = expected_score(b["rating"], a["rating"], a["rd"], team_size=b["size"])
        total = s_a + s_b
        prob_a = round((s_a / total) * 100.0, 1) if total > 0 else 50.0
        prob_b = round(100.0 - prob_a, 1)
        return {
            "mode": "two_team",
            "prob_a": prob_a,
            "prob_b": prob_b,
            "rating_a": round(a["rating"], 1),
            "rating_b": round(b["rating"], 1),
        }

    # Tournament (3+ teams): average pairwise expected score normalized to 100%
    raw_scores = []
    for i, ti in enumerate(team_stats):
        pair_sum = 0.0
        for j, tj in enumerate(team_stats):
            if i == j:
                continue
            pair_sum += expected_score(ti["rating"], tj["rating"], tj["rd"], team_size=ti["size"])
        raw_scores.append(pair_sum / max(1, len(team_stats) - 1))

    total_raw = sum(raw_scores) or 1.0
    sorted_indices = sorted(range(len(team_stats)), key=lambda idx: team_stats[idx]["rating"], reverse=True)
    ranks = {idx: rank + 1 for rank, idx in enumerate(sorted_indices)}

    teams_out = []
    for i, ti in enumerate(team_stats):
        teams_out.append({
            "label": ti["label"],
            "prob": round((raw_scores[i] / total_raw) * 100.0, 1),
            "rank": ranks[i],
            "rating": round(ti["rating"], 1),
        })

    return {
        "mode": "tournament",
        "teams": teams_out,
    }


def _count_eligible_voters(acc_conn) -> int:
    row = acc_conn.execute(
        "SELECT COUNT(*) AS cnt FROM users WHERE is_approved = 1 AND username NOT LIKE '_mvp_proxy_%'"
    ).fetchone()
    return int(row["cnt"]) if row else 0


def _sync_lineup_participation(acc_conn, lineup_id: int) -> tuple[int, int, float]:
    """Recalculate actual_voter_count and participation_rate on both match_lineups and match_bets."""
    lineup_row = acc_conn.execute(
        "SELECT eligible_voter_count FROM match_lineups WHERE id = ?",
        (int(lineup_id),),
    ).fetchone()
    eligible = int(lineup_row["eligible_voter_count"]) if lineup_row and lineup_row["eligible_voter_count"] else 0
    if eligible <= 0:
        eligible = _count_eligible_voters(acc_conn)

    cnt_row = acc_conn.execute(
        "SELECT COUNT(*) AS cnt FROM match_bets WHERE lineup_id = ?",
        (int(lineup_id),),
    ).fetchone()
    actual = int(cnt_row["cnt"]) if cnt_row else 0
    rate = round(min(1.0, actual / max(1, eligible)), 4) if eligible > 0 else 0.0

    acc_conn.execute(
        """
        UPDATE match_lineups
        SET eligible_voter_count = ?, actual_voter_count = ?, participation_rate = ?
        WHERE id = ?
        """,
        (eligible, actual, rate, int(lineup_id)),
    )
    acc_conn.execute(
        """
        UPDATE match_bets
        SET lineup_voter_count = ?, lineup_participation_rate = ?
        WHERE lineup_id = ?
        """,
        (actual, rate, int(lineup_id)),
    )
    return eligible, actual, rate


def lock_match_lineup(
    acc_conn,
    *,
    match_date: str,
    pitch: str,
    num_teams: int,
    rating_type: str,
    kickoff_at: str,
    teams: list[dict],
    glicko_forecast: dict,
    planner_event_id: int | None = None,
    title: str | None = None,
    created_by_user_id: int | None = None,
) -> int:
    """Lock generated teams for a matchday so members can place bets and admins get prefilled teams."""
    now_iso = get_cologne_timestamp_str()
    eligible_count = _count_eligible_voters(acc_conn)
    # Mark any previously active 'locked' lineups as 'archived' so one current lineup stays active
    acc_conn.execute(
        "UPDATE match_lineups SET status = 'archived', updated_at = ? WHERE status = 'locked'",
        (now_iso,),
    )
    cur = acc_conn.execute(
        """
        INSERT INTO match_lineups (
            match_date, pitch, num_teams, rating_type, planner_event_id, title,
            kickoff_at, teams_json, glicko_forecast_json, status, linked_match_ids_json,
            eligible_voter_count, actual_voter_count, participation_rate,
            created_by_user_id, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'locked', '[]', ?, 0, 0.0, ?, ?, ?)
        """,
        (
            str(match_date)[:10],
            (pitch or "box").lower(),
            int(num_teams),
            (rating_type or "total").lower(),
            planner_event_id,
            title,
            str(kickoff_at).strip(),
            json.dumps(teams),
            json.dumps(glicko_forecast or {}),
            eligible_count,
            created_by_user_id,
            now_iso,
            now_iso,
        ),
    )
    acc_conn.commit()
    return int(cur.lastrowid)


def unlock_match_lineup(acc_conn, lineup_id: int) -> bool:
    """Unlock an active locked lineup."""
    now_iso = get_cologne_timestamp_str()
    cur = acc_conn.execute(
        "UPDATE match_lineups SET status = 'unlocked', updated_at = ? WHERE id = ? AND status = 'locked'",
        (now_iso, int(lineup_id)),
    )
    acc_conn.commit()
    return cur.rowcount > 0


def get_lineup_by_id(acc_conn, lineup_id: int) -> dict | None:
    row = acc_conn.execute("SELECT * FROM match_lineups WHERE id = ?", (int(lineup_id),)).fetchone()
    return dict(row) if row else None


def get_active_locked_lineup(acc_conn) -> dict | None:
    """Return the most recent active 'locked' lineup."""
    row = acc_conn.execute(
        "SELECT * FROM match_lineups WHERE status = 'locked' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def link_lineup_to_matches(acc_conn, match_date: str, pitch: str, match_ids: list[str]) -> int | None:
    """Link saved match_ids to the matching locked/completed lineup for that date and pitch."""
    if not match_ids:
        return None
    norm_date = str(match_date)[:10]
    norm_pitch = (pitch or "box").strip().lower()
    row = acc_conn.execute(
        """
        SELECT * FROM match_lineups
        WHERE match_date = ? AND pitch = ? AND status IN ('locked', 'completed')
        ORDER BY id DESC LIMIT 1
        """,
        (norm_date, norm_pitch),
    ).fetchone()
    if not row:
        return None

    try:
        existing = json.loads(row["linked_match_ids_json"] or "[]")
    except (ValueError, TypeError):
        existing = []
    merged = list(dict.fromkeys([str(m) for m in existing] + [str(m) for m in match_ids]))
    now_iso = get_cologne_timestamp_str()
    acc_conn.execute(
        """
        UPDATE match_lineups
        SET linked_match_ids_json = ?, status = 'completed', updated_at = ?
        WHERE id = ?
        """,
        (json.dumps(merged), now_iso, int(row["id"])),
    )
    acc_conn.commit()
    return int(row["id"])


def _default_tournament_probs(ranked_labels: list[str]) -> dict[str, float]:
    """Return realistic default win probabilities for a ranked tournament prediction."""
    n = len(ranked_labels)
    if n == 3:
        weights = [55.0, 33.0, 12.0]
    else:
        raw = [(n - i) ** 1.3 for i in range(n)]
        total = sum(raw) or 1.0
        weights = [round(w * 100.0 / total, 1) for w in raw]
        diff = round(100.0 - sum(weights), 1)
        weights[-1] = round(weights[-1] + diff, 1)
    return {lbl: weights[idx] for idx, lbl in enumerate(ranked_labels)}


def cast_match_bet(
    acc_conn,
    lineup_id: int,
    user_id: int,
    *,
    prob_a: float | None = None,
    prob_draw: float | None = None,
    prob_b: float | None = None,
    tournament_ranks: list[str] | None = None,
    tournament_probs: dict | None = None,
    now_dt: datetime | None = None,
) -> dict:
    """Validate and upsert a user's bet on a locked lineup."""
    lineup = get_lineup_by_id(acc_conn, lineup_id)
    if not lineup:
        raise ValueError("Aufstellung wurde nicht gefunden.")
    if lineup["status"] not in ("locked", "completed"):
        raise ValueError("Diese Aufstellung ist nicht mehr aktiv.")
    if not is_lineup_betting_open(lineup["kickoff_at"], now_dt=now_dt):
        raise ValueError("Die Tippabgabe ist seit Spielbeginn geschlossen.")

    num_teams = int(lineup["num_teams"] or 2)
    teams = json.loads(lineup["teams_json"] or "[]")
    team_labels = [t.get("label") for t in teams]

    perceived_fairness = None
    ranks_json = None
    probs_json = None

    if num_teams == 2:
        try:
            pa = float(prob_a if prob_a is not None else 0.0)
            pd = float(prob_draw if prob_draw is not None else 0.0)
            pb = float(prob_b if prob_b is not None else 0.0)
        except (TypeError, ValueError):
            raise ValueError("Ungültige Wahrscheinlichkeitswerte.")
        if pa < 0 or pd < 0 or pb < 0 or abs((pa + pd + pb) - 100.0) > 0.5:
            raise ValueError("Die Wahrscheinlichkeiten müssen zusammen 100% ergeben.")
        # Normalize cleanly to exact 100.0 sum
        total = pa + pd + pb
        if total > 0:
            pa = round(pa * 100.0 / total, 1)
            pd = round(pd * 100.0 / total, 1)
            pb = round(100.0 - pa - pd, 1)
        perceived_fairness = round(max(0.0, 100.0 - abs(pa - pb)), 1)
    else:
        pa = pd = pb = None
        if isinstance(tournament_probs, dict) and tournament_probs:
            parsed_probs = {}
            for lbl in team_labels:
                try:
                    val = float(tournament_probs.get(lbl, 0.0))
                except (TypeError, ValueError):
                    raise ValueError("Ungültige Wahrscheinlichkeitswerte.")
                if val < 0:
                    raise ValueError("Wahrscheinlichkeiten dürfen nicht negativ sein.")
                parsed_probs[lbl] = val
            total_p = sum(parsed_probs.values())
            if abs(total_p - 100.0) > 0.8 or total_p <= 0:
                raise ValueError("Die Wahrscheinlichkeiten müssen zusammen 100% ergeben.")
            norm_probs = {lbl: round(v * 100.0 / total_p, 1) for lbl, v in parsed_probs.items()}
            # Adjust last label for exact 100.0 sum
            diff = round(100.0 - sum(norm_probs.values()), 1)
            last_lbl = team_labels[-1]
            norm_probs[last_lbl] = round(norm_probs[last_lbl] + diff, 1)
            probs_json = json.dumps(norm_probs)
            # Implicit ranking sorted descending by probability (tie-breaker: team order)
            ranked = sorted(team_labels, key=lambda l: (-norm_probs[l], team_labels.index(l)))
            ranks_json = json.dumps(ranked)
            perceived_fairness = round(max(0.0, 100.0 - (max(norm_probs.values()) - min(norm_probs.values()))), 1)
        else:
            cleaned = [str(x).strip() for x in (tournament_ranks or []) if str(x).strip()]
            if len(cleaned) != len(team_labels) or set(cleaned) != set(team_labels):
                raise ValueError("Bitte weise jedem Team genau einen Platz (1., 2., 3., ...) zu.")
            ranks_json = json.dumps(cleaned)
            default_probs = _default_tournament_probs(cleaned)
            probs_json = json.dumps(default_probs)
            perceived_fairness = round(max(0.0, 100.0 - (max(default_probs.values()) - min(default_probs.values()))), 1)

    now_iso = get_cologne_timestamp_str()
    acc_conn.execute(
        """
        INSERT INTO match_bets (
            lineup_id, user_id, prob_a, prob_draw, prob_b,
            tournament_ranks_json, tournament_probs_json, perceived_fairness, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(lineup_id, user_id) DO UPDATE SET
            prob_a = excluded.prob_a,
            prob_draw = excluded.prob_draw,
            prob_b = excluded.prob_b,
            tournament_ranks_json = excluded.tournament_ranks_json,
            tournament_probs_json = excluded.tournament_probs_json,
            perceived_fairness = excluded.perceived_fairness,
            updated_at = excluded.updated_at
        """,
        (int(lineup_id), int(user_id), pa, pd, pb, ranks_json, probs_json, perceived_fairness, now_iso, now_iso),
    )
    eligible, actual, rate = _sync_lineup_participation(acc_conn, int(lineup_id))
    acc_conn.commit()
    return {
        "lineup_id": int(lineup_id),
        "prob_a": pa,
        "prob_draw": pd,
        "prob_b": pb,
        "tournament_ranks": json.loads(ranks_json) if ranks_json else None,
        "tournament_probs": json.loads(probs_json) if probs_json else None,
        "perceived_fairness": perceived_fairness,
        "eligible_voter_count": eligible,
        "actual_voter_count": actual,
        "participation_rate": rate,
    }


def build_lineup_betting_summary(acc_conn, lineup: dict, current_user_id: int | None = None) -> dict:
    """Build full lineup + community forecast + Glicko-2 forecast + individual bets payload."""
    teams = json.loads(lineup["teams_json"] or "[]")
    glicko_forecast = json.loads(lineup.get("glicko_forecast_json") or "{}")
    linked_match_ids = json.loads(lineup.get("linked_match_ids_json") or "[]")
    num_teams = int(lineup["num_teams"] or 2)

    bet_rows = acc_conn.execute(
        """
        SELECT b.*, u.username, u.attendance_name
        FROM match_bets b
        JOIN users u ON u.id = b.user_id
        WHERE b.lineup_id = ?
        ORDER BY b.updated_at DESC, b.id DESC
        """,
        (int(lineup["id"]),),
    ).fetchall()

    bets_list = []
    user_bet = None
    for row in bet_rows:
        display_name = (row["attendance_name"] or row["username"] or f"User #{row['user_id']}").strip()
        t_ranks = json.loads(row["tournament_ranks_json"]) if row["tournament_ranks_json"] else None
        raw_t_probs = row["tournament_probs_json"] if "tournament_probs_json" in row.keys() else None
        t_probs = json.loads(raw_t_probs) if raw_t_probs else None
        item = {
            "user_id": int(row["user_id"]),
            "display_name": display_name,
            "prob_a": row["prob_a"],
            "prob_draw": row["prob_draw"],
            "prob_b": row["prob_b"],
            "tournament_ranks": t_ranks,
            "tournament_probs": t_probs,
            "perceived_fairness": row["perceived_fairness"],
            "updated_at": row["updated_at"],
        }
        bets_list.append(item)
        if current_user_id is not None and int(row["user_id"]) == int(current_user_id):
            user_bet = item

    bet_count = len(bets_list)
    if num_teams == 2:
        if bet_count > 0:
            avg_a = round(sum(b["prob_a"] or 0.0 for b in bets_list) / bet_count, 1)
            avg_d = round(sum(b["prob_draw"] or 0.0 for b in bets_list) / bet_count, 1)
            avg_b = round(100.0 - avg_a - avg_d, 1)
            fair_vals = [b["perceived_fairness"] for b in bets_list if b["perceived_fairness"] is not None]
            avg_fair = round(sum(fair_vals) / len(fair_vals), 1) if fair_vals else None
        else:
            avg_a = avg_d = avg_b = avg_fair = None
        community_forecast = {
            "mode": "two_team",
            "prob_a": avg_a,
            "prob_draw": avg_d,
            "prob_b": avg_b,
            "avg_fairness": avg_fair,
        }
    else:
        team_labels = [t.get("label") for t in teams]
        rank_sums = {lbl: 0.0 for lbl in team_labels}
        prob_sums = {lbl: 0.0 for lbl in team_labels}
        prob_count = 0
        first_counts = {lbl: 0 for lbl in team_labels}
        for b in bets_list:
            if b.get("tournament_probs"):
                prob_count += 1
                for lbl in team_labels:
                    prob_sums[lbl] += float(b["tournament_probs"].get(lbl, 0.0))
            for pos_idx, lbl in enumerate(b.get("tournament_ranks") or []):
                if lbl in rank_sums:
                    rank_sums[lbl] += (pos_idx + 1)
                    if pos_idx == 0:
                        first_counts[lbl] += 1
        t_summary = []
        for lbl in team_labels:
            avg_rank = round(rank_sums[lbl] / bet_count, 2) if bet_count > 0 else None
            avg_prob = round(prob_sums[lbl] / prob_count, 1) if prob_count > 0 else None
            first_pct = round((first_counts[lbl] / bet_count) * 100.0, 1) if bet_count > 0 else None
            t_summary.append({
                "label": lbl,
                "avg_prob": avg_prob,
                "avg_rank": avg_rank,
                "first_place_pct": first_pct,
            })
        t_summary.sort(
            key=lambda x: (
                x["avg_prob"] is None,
                -(x["avg_prob"] or 0.0),
                x["avg_rank"] is None,
                x["avg_rank"] if x["avg_rank"] is not None else 999,
            )
        )
        fair_vals = [b["perceived_fairness"] for b in bets_list if b["perceived_fairness"] is not None]
        avg_fair = round(sum(fair_vals) / len(fair_vals), 1) if fair_vals else None
        community_forecast = {
            "mode": "tournament",
            "teams": t_summary,
            "avg_fairness": avg_fair,
        }

    kickoff_dt = parse_kickoff_datetime(lineup["kickoff_at"])
    return {
        "id": int(lineup["id"]),
        "match_date": lineup["match_date"],
        "pitch": lineup["pitch"],
        "num_teams": num_teams,
        "rating_type": lineup["rating_type"],
        "planner_event_id": lineup["planner_event_id"],
        "title": lineup["title"] or "Spieltag",
        "kickoff_at": lineup["kickoff_at"],
        "kickoff_formatted": kickoff_dt.strftime("%d.%m.%Y um %H:%M Uhr"),
        "kickoff_short": kickoff_dt.strftime("%d.%m., %H:%M"),
        "is_betting_open": is_lineup_betting_open(lineup["kickoff_at"]),
        "status": lineup["status"],
        "teams": teams,
        "glicko_forecast": glicko_forecast,
        "community_forecast": community_forecast,
        "bet_count": bet_count,
        "eligible_voter_count": int(lineup.get("eligible_voter_count") or 0),
        "actual_voter_count": int(lineup.get("actual_voter_count") or bet_count),
        "participation_rate": float(lineup.get("participation_rate") or 0.0),
        "user_bet": user_bet,
        "bets": bets_list,
        "linked_match_ids": linked_match_ids,
    }


def strip_glicko_from_lineup_summary(summary: dict | None) -> dict | None:
    """Remove all Glicko rating/RD/forecast fields for users without Glicko permission."""
    if not summary:
        return summary
    cleaned = dict(summary)
    cleaned.pop("glicko_forecast", None)
    cleaned_teams = []
    for t in summary.get("teams", []):
        t_copy = dict(t)
        t_copy.pop("rating", None)
        t_copy.pop("rd", None)
        t_copy.pop("rating_std", None)
        cleaned_teams.append(t_copy)
    cleaned["teams"] = cleaned_teams
    return cleaned


def get_lineups_by_match_ids(acc_conn, match_ids: list[str], current_user_id: int | None = None) -> dict[str, dict]:
    """Map each match_id to its linked lineup betting summary (if any)."""
    if not match_ids:
        return {}
    rows = acc_conn.execute(
        """
        SELECT * FROM match_lineups
        WHERE linked_match_ids_json IS NOT NULL AND linked_match_ids_json != '[]'
        ORDER BY id DESC
        """
    ).fetchall()
    wanted = set(str(m) for m in match_ids)
    result = {}
    for row in rows:
        try:
            linked = json.loads(row["linked_match_ids_json"] or "[]")
        except (ValueError, TypeError):
            continue
        matched_ids = [str(m) for m in linked if str(m) in wanted and str(m) not in result]
        if not matched_ids:
            continue
        summary = build_lineup_betting_summary(acc_conn, dict(row), current_user_id=current_user_id)
        for mid in matched_ids:
            result[mid] = summary
    return result


def score_two_team_bet(prob_a: float, prob_draw: float, prob_b: float, outcome: str) -> int:
    """Score a 2-team probability bet (0, 1, 2, or 3 points)."""
    pa = float(prob_a or 0.0)
    pd = float(prob_draw or 0.0)
    pb = float(prob_b or 0.0)
    if outcome == "a":
        if pa > 50.0:
            return 3
        if pa > pb and pa >= pd:
            return 2
        return 0
    if outcome == "b":
        if pb > 50.0:
            return 3
        if pb > pa and pb >= pd:
            return 2
        return 0
    if outcome == "draw":
        if pd > 50.0:
            return 3
        if pd >= 30.0:
            return 2
        if pd >= 15.0:
            return 1
        return 0
    return 0


def evaluate_lineup_outcome(lineup: dict, matches_dict: dict, all_teams: dict) -> dict | None:
    """Determine the actual matchday outcome for a lineup from saved matches, or None if not yet played."""
    try:
        teams = json.loads(lineup.get("teams_json") or "[]")
    except (ValueError, TypeError):
        return None
    if len(teams) < 2:
        return None

    try:
        linked_ids = json.loads(lineup.get("linked_match_ids_json") or "[]")
    except (ValueError, TypeError):
        linked_ids = []

    relevant_mids = [str(m) for m in linked_ids if str(m) in matches_dict]
    if not relevant_mids:
        return None

    num_teams = int(lineup.get("num_teams") or len(teams))
    if num_teams == 2:
        set_a = set(int(p) for p in teams[0].get("players", []))
        set_b = set(int(p) for p in teams[1].get("players", []))
        wins_a = wins_b = 0
        goals_a_total = goals_b_total = 0
        for mid in relevant_mids:
            m = matches_dict[mid]
            ta, tb = all_teams.get(mid, ([], []))
            sa, sb = set(ta), set(tb)
            # Align saved match sides to locked Team A / Team B
            direct_overlap = len(sa & set_a) + len(sb & set_b)
            swapped_overlap = len(sa & set_b) + len(sb & set_a)
            if direct_overlap >= swapped_overlap:
                ga, gb = int(m["goals_a"]), int(m["goals_b"])
            else:
                ga, gb = int(m["goals_b"]), int(m["goals_a"])
            goals_a_total += ga
            goals_b_total += gb
            if ga > gb:
                wins_a += 1
            elif gb > ga:
                wins_b += 1

        if wins_a > wins_b:
            outcome = "a"
        elif wins_b > wins_a:
            outcome = "b"
        elif goals_a_total > goals_b_total:
            outcome = "a"
        elif goals_b_total > goals_a_total:
            outcome = "b"
        else:
            outcome = "draw"
        return {"mode": "two_team", "outcome": outcome}

    # Tournament (3+ teams)
    team_sets = {t["label"]: set(int(p) for p in t.get("players", [])) for t in teams}
    standings = {t["label"]: {"pts": 0, "gd": 0, "gf": 0} for t in teams}
    for mid in relevant_mids:
        m = matches_dict[mid]
        ta, tb = all_teams.get(mid, ([], []))
        sa, sb = set(ta), set(tb)
        lbl_a = max(team_sets, key=lambda l: len(team_sets[l] & sa))
        lbl_b = max(team_sets, key=lambda l: len(team_sets[l] & sb))
        if lbl_a == lbl_b:
            continue
        ga, gb = int(m["goals_a"]), int(m["goals_b"])
        standings[lbl_a]["gf"] += ga
        standings[lbl_a]["gd"] += ga - gb
        standings[lbl_b]["gf"] += gb
        standings[lbl_b]["gd"] += gb - ga
        if ga > gb:
            standings[lbl_a]["pts"] += 3
        elif gb > ga:
            standings[lbl_b]["pts"] += 3
        else:
            standings[lbl_a]["pts"] += 1
            standings[lbl_b]["pts"] += 1

    ordered = sorted(
        standings.keys(),
        key=lambda l: (standings[l]["pts"], standings[l]["gd"], standings[l]["gf"]),
        reverse=True,
    )
    # Allow tied teams to match any tied rank position
    rank_sets = [set() for _ in ordered]
    for idx, lbl in enumerate(ordered):
        key = (standings[lbl]["pts"], standings[lbl]["gd"], standings[lbl]["gf"])
        for j, other in enumerate(ordered):
            if (standings[other]["pts"], standings[other]["gd"], standings[other]["gf"]) == key:
                rank_sets[j].add(lbl)
    return {"mode": "tournament", "ordered": ordered, "rank_sets": rank_sets}


def get_nostradamus_leaderboard(acc_conn, main_conn) -> list[dict]:
    """Compute the Nostradamus Challenge leaderboard across all evaluated matchdays."""
    from scripts.database.db_matches import get_all_match_teams, get_matches

    lineups = acc_conn.execute(
        "SELECT * FROM match_lineups WHERE linked_match_ids_json IS NOT NULL AND linked_match_ids_json != '[]'"
    ).fetchall()
    if not lineups:
        return []

    matches_dict = get_matches(main_conn)
    all_teams = get_all_match_teams(main_conn)

    user_totals = {}
    for l_row in lineups:
        lineup = dict(l_row)
        evaluated = evaluate_lineup_outcome(lineup, matches_dict, all_teams)
        if not evaluated:
            continue

        bets = acc_conn.execute(
            """
            SELECT b.*, u.username, u.attendance_name, u.player_id
            FROM match_bets b
            JOIN users u ON u.id = b.user_id
            WHERE b.lineup_id = ?
            """,
            (int(lineup["id"]),),
        ).fetchall()

        for b in bets:
            uid = int(b["user_id"])
            if uid not in user_totals:
                d_name = (b["attendance_name"] or b["username"] or f"User #{uid}").strip()
                user_totals[uid] = {
                    "user_id": uid,
                    "player_id": b["player_id"],
                    "display_name": d_name,
                    "points": 0,
                    "bets_evaluated": 0,
                    "perfect_hits": 0,
                }

            pts = 0
            if evaluated["mode"] == "two_team":
                pts = score_two_team_bet(b["prob_a"], b["prob_draw"], b["prob_b"], evaluated["outcome"])
                if pts == 3:
                    user_totals[uid]["perfect_hits"] += 1
            else:
                try:
                    ranks = json.loads(b["tournament_ranks_json"] or "[]")
                except (ValueError, TypeError):
                    ranks = []
                rank_sets = evaluated["rank_sets"]
                for idx, lbl in enumerate(ranks):
                    if idx < len(rank_sets) and lbl in rank_sets[idx]:
                        pts += 1
                if rank_sets and pts == len(rank_sets):
                    user_totals[uid]["perfect_hits"] += 1

            user_totals[uid]["points"] += pts
            user_totals[uid]["bets_evaluated"] += 1

    board = []
    for entry in user_totals.values():
        n_bets = entry["bets_evaluated"]
        entry["avg_points"] = round(entry["points"] / n_bets, 2) if n_bets > 0 else 0.0
        board.append(entry)

    board.sort(key=lambda x: (-x["points"], -x["avg_points"], -x["perfect_hits"], x["display_name"].lower()))
    return board

