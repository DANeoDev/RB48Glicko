"""Tournament standings abstraction and streak-outcome helpers."""

from __future__ import annotations


def _match_cluster(team_set: frozenset[int], clusters: list[dict]) -> int | None:
    """Find best matching existing team cluster by exact match or >= 50% overlap."""
    if not team_set:
        return None
    for idx, cl in enumerate(clusters):
        if team_set == cl["players"]:
            return idx
    best_idx = None
    best_score = 0.0
    for idx, cl in enumerate(clusters):
        union_len = len(team_set | cl["players"])
        if union_len == 0:
            continue
        jaccard = len(team_set & cl["players"]) / union_len
        if jaccard >= 0.5 and jaccard > best_score:
            best_score = jaccard
            best_idx = idx
    return best_idx


def compute_tournament_standings_by_date(
    matches_dict: dict,
    all_teams: dict,
    players: dict | None = None,
) -> dict[str, dict]:
    """Compute final standings and streak outcomes for each date with is_tournament=True matches."""
    by_date: dict[str, list[dict]] = {}
    for mid, m in sorted(matches_dict.items(), key=lambda item: (item[1].get("date", ""), item[0])):
        if m.get("is_tournament"):
            by_date.setdefault(str(m.get("date", "")), []).append(m)

    result: dict[str, dict] = {}
    for m_date, day_matches in by_date.items():
        clusters: list[dict] = []
        for m in day_matches:
            mid = m["match_id"]
            ta, tb = all_teams.get(mid, ([], []))
            sa, sb = frozenset(int(p) for p in ta), frozenset(int(p) for p in tb)

            idx_a = _match_cluster(sa, clusters)
            if idx_a is None:
                idx_a = len(clusters)
                label = f"Team {chr(65 + idx_a)}" if idx_a < 26 else f"Team {idx_a + 1}"
                clusters.append({
                    "label": label,
                    "players": set(sa),
                    "games": 0,
                    "wins": 0,
                    "draws": 0,
                    "losses": 0,
                    "gf": 0,
                    "ga": 0,
                    "points": 0,
                })
            else:
                clusters[idx_a]["players"].update(sa)

            idx_b = _match_cluster(sb, clusters)
            if idx_b is None or idx_b == idx_a:
                # Ensure distinct opponent cluster if exact overlap occurred
                if idx_b is None:
                    idx_b = len(clusters)
                    label = f"Team {chr(65 + idx_b)}" if idx_b < 26 else f"Team {idx_b + 1}"
                    clusters.append({
                        "label": label,
                        "players": set(sb),
                        "games": 0,
                        "wins": 0,
                        "draws": 0,
                        "losses": 0,
                        "gf": 0,
                        "ga": 0,
                        "points": 0,
                    })
            else:
                clusters[idx_b]["players"].update(sb)

            if idx_a == idx_b:
                continue

            ga, gb = int(m.get("goals_a", 0)), int(m.get("goals_b", 0))
            ca, cb = clusters[idx_a], clusters[idx_b]
            ca["games"] += 1
            cb["games"] += 1
            ca["gf"] += ga
            ca["ga"] += gb
            cb["gf"] += gb
            cb["ga"] += ga
            if ga > gb:
                ca["wins"] += 1
                ca["points"] += 3
                cb["losses"] += 1
            elif gb > ga:
                cb["wins"] += 1
                cb["points"] += 3
                ca["losses"] += 1
            else:
                ca["draws"] += 1
                cb["draws"] += 1
                ca["points"] += 1
                cb["points"] += 1

        if not clusters:
            continue

        for cl in clusters:
            cl["gd"] = cl["gf"] - cl["ga"]
            cl["player_ids"] = sorted(cl["players"])
            if players:
                cl["player_names"] = [
                    players[pid]["aliases"][0] if pid in players and players[pid].get("aliases") else f"Player {pid}"
                    for pid in cl["player_ids"]
                ]
            else:
                cl["player_names"] = [str(pid) for pid in cl["player_ids"]]

        clusters.sort(key=lambda c: (-c["points"], -c["gd"], -c["gf"], c["label"]))

        player_outcomes: dict[int, str] = {}
        prev_key = None
        curr_rank = 0
        standings = []
        for idx, cl in enumerate(clusters):
            sort_key = (cl["points"], cl["gd"], cl["gf"])
            if sort_key != prev_key:
                curr_rank = idx + 1
                prev_key = sort_key
            outcome = "win" if curr_rank == 1 else "draw" if curr_rank == 2 else "loss"
            for pid in cl["player_ids"]:
                # If a player subbed in multiple teams, keep their best rank outcome
                existing = player_outcomes.get(pid)
                if existing is None or (existing == "loss" and outcome != "loss") or (existing == "draw" and outcome == "win"):
                    player_outcomes[pid] = outcome

            standings.append({
                "rank": curr_rank,
                "label": cl["label"],
                "player_ids": cl["player_ids"],
                "player_names": cl["player_names"],
                "games": cl["games"],
                "wins": cl["wins"],
                "draws": cl["draws"],
                "losses": cl["losses"],
                "gf": cl["gf"],
                "ga": cl["ga"],
                "gd": cl["gd"],
                "points": cl["points"],
            })

        pitches = sorted({str(m.get("pitch", "hf")).lower() for m in day_matches})
        result[m_date] = {
            "date": m_date,
            "pitch": pitches[0] if len(pitches) == 1 else "hf",
            "match_ids": [m["match_id"] for m in day_matches],
            "last_match_id": day_matches[-1]["match_id"],
            "standings": standings,
            "player_outcomes": player_outcomes,
        }

    return result
