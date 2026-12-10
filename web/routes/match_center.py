import json
from datetime import date
from scripts.utils.timezone import get_cologne_date_str
from flask import Blueprint, render_template, request, jsonify

from scripts.accounts.database import get_accounts_connection
from scripts.accounts.betting import (
    build_lineup_betting_summary,
    cast_match_bet,
    compute_glicko_forecast,
    get_active_locked_lineup,
    link_lineup_to_matches,
    lock_match_lineup,
    strip_glicko_from_lineup_summary,
    unlock_match_lineup,
)
from scripts.database.database import get_connection
from scripts.database.db_ratings import get_ratings, get_player_calibrated_priors
from scripts.database.db_matches import get_player_stats
from scripts.database.db_players import get_players, get_alias_lookup, add_alias, get_ignored_aliases, add_ignored_alias
from scripts.matches.match_entry import (
    add_match,
    next_match_id,
    create_new_player,
    CALIBRATION_LEVELS,
    CERTAINTY_LEVELS,
    process_new_matches,
)
from scripts.matchmaking.matchmaker import generate_match, _rating_objects
from scripts.matchmaking.match_parser import (
    parse_match_image,
    parse_match_text,
    resolve_player_names,
    normalize_player_name,
    MatchParserError,
)
from scripts.planner.database import (
    get_event_attendees,
    get_event_by_id,
    get_planner_connection,
    get_planner_events_for_import,
)
from web.routes.planner import resolve_active_roster_player_ids
from web.services.cache import invalidate_stats_cache
from web.services.security import require_tier, Tier, has_tier, get_current_user

match_center_bp = Blueprint("match_center", __name__)


class _EmptyParseResult(dict):
    def __bool__(self):
        return False


def _alias_candidates(players):
    lookup = {}
    for player_id, player in players.items():
        for alias in player.get("aliases", []):
            lookup.setdefault(normalize_player_name(alias).casefold(), []).append(player_id)
    return lookup


def _build_parse_result(parsed, players, ignored_aliases=None):
    ignored_set = {normalize_player_name(a).casefold() for a in (ignored_aliases or set())}
    parsed_names = parsed.get("players", [])
    verified_ids, conflicts, unmatched = resolve_player_names(parsed_names, players, ignored_aliases=ignored_aliases)
    lookup = _alias_candidates(players)

    team_a_ids = []
    external_a = 0
    for raw in parsed.get("team_a", []):
        norm = normalize_player_name(raw).casefold()
        if len(ids := lookup.get(norm, [])) == 1:
            team_a_ids.append(ids[0])
        elif norm in ignored_set:
            external_a += 1

    team_b_ids = []
    external_b = 0
    for raw in parsed.get("team_b", []):
        norm = normalize_player_name(raw).casefold()
        if len(ids := lookup.get(norm, [])) == 1:
            team_b_ids.append(ids[0])
        elif norm in ignored_set:
            external_b += 1

    return {
        "kind": parsed.get("kind", "unknown"),
        "match_date": parsed.get("match_date"),
        "players": parsed_names,
        "team_a": parsed.get("team_a", []),
        "team_b": parsed.get("team_b", []),
        "team_a_ids": team_a_ids,
        "team_b_ids": team_b_ids,
        "external_a": external_a,
        "external_b": external_b,
        "goals_a": parsed.get("goals_a"),
        "goals_b": parsed.get("goals_b"),
        "verified_ids": verified_ids,
        "conflicts": conflicts,
        "unmatched": unmatched,
    }


def _rebuild_parser_result(form, players, files=None, ignored_aliases=None):
    def integer_or_none(value):
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    action = form.get("action")
    if action in ("parse_source", "parse_image"):
        if action == "parse_source" and form.get("match_text", "").strip():
            parsed = parse_match_text(form["match_text"])
        else:
            upload = (files or request.files).get("match_image")
            if not upload or not upload.filename:
                raise MatchParserError("Please paste a WhatsApp message or choose/paste an image first.")
            parsed = parse_match_image(upload.read(), upload.mimetype)
        return _build_parse_result(parsed, players, ignored_aliases=ignored_aliases)

    return _build_parse_result({
        "kind": form.get("parsed_kind", "unknown"),
        "match_date": form.get("parsed_match_date") or None,
        "players": form.getlist("parsed_player"),
        "team_a": [x for x in form.get("parsed_team_a", "").split("||") if x],
        "team_b": [x for x in form.get("parsed_team_b", "").split("||") if x],
        "goals_a": integer_or_none(form.get("parsed_goals_a")),
        "goals_b": integer_or_none(form.get("parsed_goals_b")),
    }, players, ignored_aliases=ignored_aliases)


def _remove_resolved_name(parse_result, name):
    key = normalize_player_name(name).casefold()
    parse_result["conflicts"] = [c for c in parse_result["conflicts"] if c.get("name", "").casefold() != key]
    parse_result["unmatched"] = [u for u in parse_result["unmatched"] if u.get("name", "").casefold() != key]


def _get_prefilled_team_ids(form, team_name, players):
    values = form.getlist(team_name)
    if len(values) == 1 and "," in values[0]:
        values = values[0].split(",")
    return [int(pid) for pid in values if pid.isdigit() and int(pid) in players]


# -----------------------------------------------------------------------------
# Modular Action Handlers for match_center
# -----------------------------------------------------------------------------

def _handle_parse_action(form, files, players, connection):
    """Handle match message or match sheet image parsing via Gemini."""
    try:
        action = form.get("action")
        if action == "parse_source" and form.get("match_text", "").strip():
            parsed = parse_match_text(form["match_text"])
        else:
            upload = files.get("match_image")
            if not upload or not upload.filename:
                raise MatchParserError("Please paste a WhatsApp message or choose/paste an image first.")
            parsed = parse_match_image(upload.read(), upload.mimetype)
        ignored_aliases = get_ignored_aliases(connection)
        parse_result = _build_parse_result(parsed, players, ignored_aliases=ignored_aliases)
        selected_ids = parse_result["verified_ids"]
        parser_success = "This looks like an already played match. Review the imported facts, or check the same players for fairer possible teams." if parse_result["kind"] == "match" else None
        return parse_result, selected_ids, parser_success, None
    except MatchParserError as exc:
        empty_res = _EmptyParseResult(kind="", match_date=None, players=[], team_a=[], team_b=[], team_a_ids=[], team_b_ids=[], external_a=0, external_b=0, goals_a=None, goals_b=None, verified_ids=[], conflicts=[], unmatched=[])
        return empty_res, [], None, str(exc)


def _handle_resolve_conflicts(form, players, connection):
    ignored_aliases = get_ignored_aliases(connection)
    parse_result = _rebuild_parser_result(form, players, ignored_aliases=ignored_aliases)
    selected_ids = list(parse_result["verified_ids"])
    lookup = _alias_candidates(players)
    remaining = []
    for index, conflict in enumerate(parse_result["conflicts"]):
        detail = normalize_player_name(form.get(f"conflict_detail_{index}", ""))
        candidates = lookup.get((detail or conflict["name"]).casefold(), [])
        if len(candidates) == 1:
            selected_ids.append(candidates[0])
        elif len(candidates) > 1:
            remaining.append({"name": conflict["name"], "candidate_ids": candidates, "detail": detail})
        else:
            parse_result["unmatched"].append({"name": detail or conflict["name"], "verified": False})
    parse_result["conflicts"] = remaining
    selected_ids = list(dict.fromkeys(selected_ids))
    parser_success = "Name conflicts resolved. The confirmed identities are now selected." if not remaining else None
    return parse_result, selected_ids, parser_success


def _handle_add_parser_alias(form, connection, players, selected_ids):
    ignored_aliases = get_ignored_aliases(connection)
    parse_result = _rebuild_parser_result(form, players, ignored_aliases=ignored_aliases)
    alias = normalize_player_name(form.get("new_alias", ""))
    orig_alias = normalize_player_name(form.get("original_alias", ""))
    try:
        player_id = int(form.get("target_player_id", ""))
        lookup = get_alias_lookup(connection)
        if player_id not in players:
            raise ValueError("Selected player does not exist.")
        if not alias:
            raise ValueError("Alias cannot be empty.")
        if alias.casefold() in {a.casefold() for a in lookup}:
            raise ValueError(f"The alias '{alias}' already exists.")
        add_alias(connection, alias, player_id)
        connection.commit()
        invalidate_stats_cache()
        players = get_players(connection)
        selected_ids = list(dict.fromkeys(selected_ids + [player_id]))
        ignored_aliases = get_ignored_aliases(connection)
        parse_result = _rebuild_parser_result(form, players, ignored_aliases=ignored_aliases)
        _remove_resolved_name(parse_result, alias)
        if orig_alias:
            _remove_resolved_name(parse_result, orig_alias)
        return players, selected_ids, parse_result, f"Added '{alias}' as an alias and selected the player.", None
    except (ValueError, TypeError) as exc:
        return players, selected_ids, parse_result, None, str(exc)


def _handle_create_parser_player(form, connection, players, selected_ids):
    alias = normalize_player_name(form.get("new_alias", ""))
    positions = form.getlist("new_positions")
    calibration = form.get("calibration", "average")
    certainty = form.get("certainty", "uncertain")
    main_position = form.get("main_position") or form.get("new_main_position")
    try:
        created_id, _ = create_new_player(
            connection,
            alias,
            positions,
            calibration,
            main_position=main_position,
            certainty_level=certainty,
        )
        invalidate_stats_cache()
        players = get_players(connection)
        selected_ids = list(dict.fromkeys(selected_ids + [created_id]))
        ignored_aliases = get_ignored_aliases(connection)
        parse_result = _rebuild_parser_result(form, players, ignored_aliases=ignored_aliases)
        _remove_resolved_name(parse_result, alias)
        return players, selected_ids, parse_result, f"Created {alias} and selected them.", None
    except ValueError as exc:
        ignored_aliases = get_ignored_aliases(connection)
        parse_result = _rebuild_parser_result(form, players, ignored_aliases=ignored_aliases)
        return players, selected_ids, parse_result, None, str(exc)


def _handle_ignore_parser_player(form, connection, players, selected_ids):
    alias = normalize_player_name(form.get("target_alias") or form.get("new_alias") or "")
    try:
        if not alias:
            raise ValueError("Alias cannot be empty.")
        add_ignored_alias(connection, alias)
        connection.commit()
        ignored_aliases = get_ignored_aliases(connection)
        parse_result = _rebuild_parser_result(form, players, ignored_aliases=ignored_aliases)
        _remove_resolved_name(parse_result, alias)
        return players, selected_ids, parse_result, f"Ignored '{alias}'. This tag will count as an external guest player in matches.", None
    except ValueError as exc:
        ignored_aliases = get_ignored_aliases(connection)
        parse_result = _rebuild_parser_result(form, players, ignored_aliases=ignored_aliases)
        return players, selected_ids, parse_result, None, str(exc)


def _handle_import_planner(form, connection, selected_ids):
    planner_event_id = form.get("planner_event_id", type=int)
    if not planner_event_id:
        return selected_ids, None, None, None

    p_conn = get_planner_connection()
    a_conn = get_accounts_connection()
    try:
        ev_row = get_event_by_id(p_conn, planner_event_id)
        if not ev_row:
            return selected_ids, None, None, None
        ev = dict(ev_row)
        attendees = [dict(a) for a in get_event_attendees(p_conn, planner_event_id)]
        alias_lookup = get_alias_lookup(connection)
        active_roster = [a for a in attendees if a.get("status") == "attending"][:ev.get("max_players", 12)]
        imported_ids = resolve_active_roster_player_ids(active_roster, alias_lookup, a_conn)
        new_selected = list(dict.fromkeys(selected_ids + imported_ids))
        imported_date = ev["event_date"].split("T")[0].split(" ")[0] if ev.get("event_date") else None
        imported_pitch = ev.get("pitch", "").lower() if ev.get("pitch") else None
        title = ev.get("title") or "Spieltag"
        msg = f"Kader erfolgreich importiert ({len(imported_ids)} Spieler aus Event '{title}')."
        return new_selected, imported_date, imported_pitch, msg
    finally:
        p_conn.close()
        a_conn.close()


def _get_current_planner_event_info(connection):
    """
    Find the next upcoming event (or most recent event) in the planner,
    and resolve its attending database players.
    Returns a dict with event details and matched player IDs, or None.
    """
    p_conn = get_planner_connection()
    a_conn = get_accounts_connection()
    try:
        today_str = get_cologne_date_str()
        # Find next upcoming event (event_date >= today_str) ordered by event_date ASC
        ev_row = p_conn.execute("""
            SELECT id, event_date, pitch, max_players, title, location, status
            FROM events
            WHERE SUBSTR(event_date, 1, 10) >= ?
              AND (status IS NULL OR status != 'cancelled')
            ORDER BY event_date ASC, id ASC
            LIMIT 1
        """, (today_str,)).fetchone()

        # Fallback to the latest event if no upcoming event
        if not ev_row:
            ev_row = p_conn.execute("""
                SELECT id, event_date, pitch, max_players, title, location, status
                FROM events
                WHERE (status IS NULL OR status != 'cancelled')
                ORDER BY event_date DESC, id DESC
                LIMIT 1
            """).fetchone()

        if not ev_row:
            return None

        ev = dict(ev_row)
        attendees = [dict(a) for a in get_event_attendees(p_conn, ev["id"])]
        alias_lookup = get_alias_lookup(connection)
        all_attending = [a for a in attendees if a.get("status") == "attending"]
        active_roster = all_attending[:ev.get("max_players", 12)]
        matched_ids = resolve_active_roster_player_ids(active_roster, alias_lookup, a_conn)
        all_matched_ids = resolve_active_roster_player_ids(all_attending, alias_lookup, a_conn)

        unmatched_count = max(0, len(active_roster) - len(matched_ids))
        all_unmatched_count = max(0, len(all_attending) - len(all_matched_ids))

        formatted_date = ev["event_date"][:10]
        try:
            from scripts.utils.timezone import format_date_localized
            formatted_date = format_date_localized(ev["event_date"])
        except Exception:
            pass

        return {
            "id": ev["id"],
            "event_date": ev["event_date"],
            "date_prefix": ev["event_date"][:10],
            "formatted_date": formatted_date,
            "title": ev.get("title") or "Spieltag",
            "pitch": (ev.get("pitch") or "box").lower(),
            "max_players": ev.get("max_players", 12),
            "player_ids": matched_ids,
            "all_player_ids": all_matched_ids,
            "attending_count": len(active_roster),
            "all_attending_count": len(all_attending),
            "unmatched_count": unmatched_count,
            "all_unmatched_count": all_unmatched_count,
        }
    except Exception:
        return None
    finally:
        p_conn.close()
        a_conn.close()


def _handle_create_player(form, is_xhr, connection, players, selected_ids):
    try:
        alias = normalize_player_name(form.get("new_alias", ""))
        positions = form.getlist("new_positions")
        calibration = form.get("calibration", "average")
        certainty = form.get("certainty", "uncertain")
        main_position = form.get("main_position") or form.get("new_main_position")
        target_team = form.get("target_team", "a")
        created_id, values = create_new_player(
            connection,
            alias,
            positions,
            calibration,
            main_position=main_position,
            certainty_level=certainty,
        )
        invalidate_stats_cache()
        selected_ids.append(created_id)
        success = f"Created {alias.strip()} and added them to the match."
        cal_msg = f"Calibration rating: {values['rating']:.1f} (RD {values['rd']:.1f})."
        players = get_players(connection)
        selected_ids = list(dict.fromkeys(selected_ids))
        if is_xhr:
            return players, selected_ids, success, None, cal_msg, jsonify({
                "success": True,
                "player_id": created_id,
                "alias": alias,
                "rating": values["rating"],
                "rd": values["rd"],
                "target_team": target_team,
                "main_position": main_position,
                "message": success,
            })
        return players, selected_ids, success, None, cal_msg, None
    except ValueError as exc:
        err = str(exc)
        if is_xhr:
            return players, selected_ids, None, err, None, (jsonify({"success": False, "error": err}), 400)
        return players, selected_ids, None, err, None, None


def _handle_save_match(data, is_xhr, connection, players):
    try:
        matches_list = None
        if hasattr(data, "get"):
            matches_json = data.get("matches_json")
            if matches_json:
                matches_list = json.loads(matches_json)
            elif data.get("matches"):
                matches_list = data.get("matches")

        if not matches_list:
            matches_list = [{
                "date": data.get("date", get_cologne_date_str()),
                "pitch": data.get("pitch", "box"),
                "team_a": _get_prefilled_team_ids(data, "team_a", players) if hasattr(data, "getlist") else [int(p) for p in data.get("team_a", []) if str(p).isdigit() and int(p) in players],
                "team_b": _get_prefilled_team_ids(data, "team_b", players) if hasattr(data, "getlist") else [int(p) for p in data.get("team_b", []) if str(p).isdigit() and int(p) in players],
                "external_a": int(data.get("external_a", "0") or 0),
                "external_b": int(data.get("external_b", "0") or 0),
                "goals_a": int(data.get("goals_a", "0") or 0),
                "goals_b": int(data.get("goals_b", "0") or 0),
            }]

        parsed_matches = []
        for idx, m in enumerate(matches_list, start=1):
            m_date = m.get("date") or (data.get("date") if hasattr(data, "get") else None) or get_cologne_date_str()
            m_pitch = m.get("pitch") or (data.get("pitch") if hasattr(data, "get") else None) or "box"
            if m_pitch not in ("box", "hf"):
                raise ValueError(f"Spiel {idx}: Ungültiges Platzformat '{m_pitch}'.")
            date.fromisoformat(m_date)

            raw_team_a = m.get("team_a", [])
            raw_team_b = m.get("team_b", [])
            if isinstance(raw_team_a, str):
                raw_team_a = [p.strip() for p in raw_team_a.split(",") if p.strip()]
            if isinstance(raw_team_b, str):
                raw_team_b = [p.strip() for p in raw_team_b.split(",") if p.strip()]

            m_team_a = [int(p) for p in raw_team_a if str(p).isdigit() and int(p) in players]
            m_team_b = [int(p) for p in raw_team_b if str(p).isdigit() and int(p) in players]
            m_ext_a = int(m.get("external_a", 0) or 0)
            m_ext_b = int(m.get("external_b", 0) or 0)

            if m_ext_a < 0 or m_ext_b < 0:
                raise ValueError(f"Spiel {idx}: Externe Spieleranzahl darf nicht negativ sein.")
            if (not m_team_a and m_ext_a == 0) or (not m_team_b and m_ext_b == 0):
                raise ValueError(f"Spiel {idx}: Beide Teams benötigen mindestens einen Spieler.")
            if len(m_team_a) != len(set(m_team_a)) or len(m_team_b) != len(set(m_team_b)):
                raise ValueError(f"Spiel {idx}: Ein Spieler darf nicht mehrfach im selben Team vorkommen.")
            if set(m_team_a) & set(m_team_b):
                raise ValueError(f"Spiel {idx}: Ein Spieler darf nicht in beiden Teams gleichzeitig spielen.")

            goals_a_int = int(m.get("goals_a", 0))
            goals_b_int = int(m.get("goals_b", 0))
            if goals_a_int < 0 or goals_b_int < 0:
                raise ValueError(f"Spiel {idx}: Tore dürfen nicht negativ sein.")

            raw_is_tourn = m.get("is_tournament")
            if raw_is_tourn is None and hasattr(data, "get"):
                raw_is_tourn = data.get("is_tournament")
            m_is_tournament = (
                raw_is_tourn is True
                or str(raw_is_tourn).strip().lower() in ("1", "true", "on", "yes")
            )

            parsed_matches.append({
                "date": m_date,
                "pitch": m_pitch,
                "team_a": m_team_a,
                "team_b": m_team_b,
                "external_a": m_ext_a,
                "external_b": m_ext_b,
                "goals_a": goals_a_int,
                "goals_b": goals_b_int,
                "is_tournament": m_is_tournament,
            })

        created_match_ids = []
        for m in parsed_matches:
            match_id = add_match(
                connection,
                m["date"],
                m["pitch"],
                m["team_a"],
                m["team_b"],
                m["goals_a"],
                m["goals_b"],
                len(m["team_a"]) + m["external_a"],
                len(m["team_b"]) + m["external_b"],
                is_tournament=m["is_tournament"],
            )
            created_match_ids.append(match_id)

        processed = process_new_matches(connection)
        invalidate_stats_cache()

        acc_conn = get_accounts_connection()
        try:
            link_lineup_to_matches(acc_conn, parsed_matches[0]["date"], parsed_matches[0]["pitch"], created_match_ids)
        finally:
            acc_conn.close()

        if len(created_match_ids) == 1:
            success = f"Saved: {created_match_ids[0]} and Glicko ratings updated ({processed} match calculated)."
        else:
            success = f"Saved: {len(created_match_ids)} matches ({', '.join(created_match_ids)}) and Glicko ratings updated for this evening."

        if is_xhr:
            next_id = next_match_id(connection, parsed_matches[-1]["date"])
            return success, None, jsonify({
                "success": True,
                "match_id": created_match_ids[0],
                "match_ids": created_match_ids,
                "message": success,
                "next_match_id": next_id,
            })
        return success, None, None
    except (ValueError, RuntimeError) as exc:
        err = str(exc)
        if is_xhr:
            return None, err, (jsonify({"success": False, "error": err}), 400)
        return None, err, None


# -----------------------------------------------------------------------------
# Main Route Controller
# -----------------------------------------------------------------------------

@match_center_bp.route("/match-center", methods=["GET", "POST"])
@require_tier(Tier.USER)
def match_center():
    connection = get_connection()
    try:
        players = get_players(connection)
        ratings = get_ratings(connection)

        mode = request.form.get("mode", request.args.get("mode", "total"))
        mode = mode if mode in ("total", "pitch") else "total"
        pitch = request.form.get("pitch", request.args.get("pitch", "box"))
        pitch = pitch if pitch in ("box", "hf") else "box"
        rating_type = "total" if mode == "total" else pitch
        try:
            num_teams = int(request.form.get("num_teams", request.args.get("num_teams", 2)) or 2)
        except (TypeError, ValueError):
            num_teams = 2
        num_teams = max(2, min(10, num_teams))
        raw_rotate = str(request.form.get("rotate_pairs", request.args.get("rotate_pairs", ""))).strip().lower()
        rotate_pairs = raw_rotate in ("1", "true", "on", "yes")
        raw_include_gk = str(request.form.get("include_gk", request.args.get("include_gk", ""))).strip().lower()
        include_gk = raw_include_gk in ("1", "true", "on", "yes")

        raw_players = request.form.getlist("players") or request.args.getlist("players")
        if len(raw_players) == 1 and "," in raw_players[0]:
            raw_players = [p.strip() for p in raw_players[0].split(",") if p.strip()]
        selected_ids = [int(pid) for pid in raw_players if str(pid).strip().isdigit() and int(pid) in players]

        result = None
        seed = None
        parse_result = _EmptyParseResult(kind="", match_date=None, players=[], team_a=[], team_b=[], team_a_ids=[], team_b_ids=[], external_a=0, external_b=0, goals_a=None, goals_b=None, verified_ids=[], conflicts=[], unmatched=[])
        parse_error = None
        parser_success = None
        success = None
        error = None
        calibration_message = None
        req_data = (request.get_json(silent=True) or {}) if request.is_json else request.form
        action = req_data.get("action") if request.method == "POST" else None
        imported_planner_date = None
        is_xhr = request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.is_json

        current_planner_event = _get_current_planner_event_info(connection)
        if request.method == "GET" and "pitch" not in request.args and current_planner_event and current_planner_event.get("pitch") in ("box", "hf"):
            pitch = current_planner_event["pitch"]
            if mode != "total":
                rating_type = pitch
        if request.args.get("apply_current_planner") and current_planner_event and current_planner_event.get("player_ids"):
            planner_pids = (
                current_planner_event.get("all_player_ids") or current_planner_event["player_ids"]
                if num_teams >= 3
                else current_planner_event["player_ids"]
            )
            selected_ids = [int(pid) for pid in planner_pids if int(pid) in players]
            if current_planner_event.get("pitch") in ("box", "hf"):
                pitch = current_planner_event["pitch"]
                if mode != "total":
                    rating_type = pitch

        if request.method == "POST":
            admin_actions = {
                "parse_image", "parse_source", "resolve_conflicts", "add_parser_alias",
                "create_parser_player", "ignore_parser_player", "import_planner",
                "create_player", "save", "save_batch", "lock_lineup", "unlock_lineup",
            }
            if action in admin_actions and not has_tier(Tier.ADMIN):
                if is_xhr:
                    return jsonify({"success": False, "error": "Administrator-Rechte erforderlich."}), 403
                error = "Administrator-Rechte erforderlich für KI-Parser und Matcheingabe."

            elif action in ("parse_image", "parse_source"):
                parse_result, selected_ids, parser_success, parse_error = _handle_parse_action(request.form, request.files, players, connection)

            elif action == "resolve_conflicts":
                parse_result, selected_ids, parser_success = _handle_resolve_conflicts(request.form, players, connection)

            elif action == "add_parser_alias":
                players, selected_ids, parse_result, parser_success, parse_error = _handle_add_parser_alias(request.form, connection, players, selected_ids)

            elif action == "create_parser_player":
                players, selected_ids, parse_result, parser_success, parse_error = _handle_create_parser_player(request.form, connection, players, selected_ids)

            elif action == "ignore_parser_player":
                players, selected_ids, parse_result, parser_success, parse_error = _handle_ignore_parser_player(request.form, connection, players, selected_ids)

            elif action == "import_planner":
                selected_ids, imported_planner_date, imported_planner_pitch, parser_success = _handle_import_planner(request.form, connection, selected_ids)
                if imported_planner_pitch and imported_planner_pitch in ("box", "hf"):
                    pitch = imported_planner_pitch
                    if mode != "total":
                        rating_type = pitch

            elif action == "apply_current_planner":
                if current_planner_event and current_planner_event.get("player_ids"):
                    planner_pids = (
                        current_planner_event.get("all_player_ids") or current_planner_event["player_ids"]
                        if num_teams >= 3
                        else current_planner_event["player_ids"]
                    )
                    selected_ids = [int(pid) for pid in planner_pids if int(pid) in players]
                    if current_planner_event.get("pitch") in ("box", "hf"):
                        pitch = current_planner_event["pitch"]
                        if mode != "total":
                            rating_type = pitch
                    success = f"Aktueller Spieltag '{current_planner_event['title']}' angewendet ({len(selected_ids)} Spieler markiert)."

            elif action == "create_player":
                players, selected_ids, success, error, calibration_message, xhr_resp = _handle_create_player(request.form, is_xhr, connection, players, selected_ids)
                if xhr_resp:
                    return xhr_resp

            elif action in ("save", "save_batch"):
                success, error, xhr_resp = _handle_save_match(req_data, is_xhr, connection, players)
                if xhr_resp:
                    return xhr_resp

            elif action in ("generate", "reroll"):
                try:
                    seed = int(request.form.get("seed")) if request.form.get("seed") is not None else None
                except ValueError:
                    seed = None
                if len(selected_ids) >= num_teams:
                    result = generate_match(
                        selected_ids,
                        players,
                        ratings,
                        rating_type,
                        seed=seed,
                        num_teams=num_teams,
                        rotate_pairs=rotate_pairs,
                        connection=connection,
                        pitch=pitch,
                        include_gk=include_gk,
                    )
                    if result and result.get("teams"):
                        rating_objs = _rating_objects(ratings, selected_ids, rating_type)
                        result["glicko_forecast"] = compute_glicko_forecast(result["teams"], rating_objs, rating_type)
                        serializable_teams = [
                            {
                                "label": t["label"],
                                "players": t["players"],
                                "rating": round(float(t["rating"].rating), 1),
                                "rd": round(float(t["rating"].rd), 1),
                                "rating_std": round(float(t.get("rating_std", 0.0)), 1),
                                "considered_positions": t.get("considered_positions", {}),
                            }
                            for t in result["teams"]
                        ]
                        result["teams_json"] = json.dumps(serializable_teams)
                else:
                    error = f"Für {num_teams} Teams müssen mindestens {num_teams} Spieler ausgewählt sein."

            elif action == "lock_lineup":
                try:
                    raw_teams_json = request.form.get("teams_json", "[]")
                    teams_payload = json.loads(raw_teams_json)
                    if not isinstance(teams_payload, list) or len(teams_payload) < 2:
                        raise ValueError("Ungültige Team-Daten zum Einloggen.")
                    lock_date = (request.form.get("lock_match_date") or "").strip()[:10] or get_cologne_date_str()
                    lock_time = (request.form.get("lock_kickoff_time") or "20:00").strip()[:5]
                    if len(lock_time) != 5 or ":" not in lock_time:
                        lock_time = "20:00"
                    kickoff_at = f"{lock_date} {lock_time}"
                    lock_pitch = (request.form.get("pitch") or pitch or "box").strip().lower()
                    if lock_pitch not in ("box", "hf"):
                        lock_pitch = "box"
                    lock_num_teams = max(2, len(teams_payload))
                    lock_rating_type = (request.form.get("rating_type") or rating_type or "total").strip().lower()
                    raw_ev_id = request.form.get("planner_event_id")
                    planner_ev_id = int(raw_ev_id) if raw_ev_id and str(raw_ev_id).isdigit() else None
                    lock_title = (request.form.get("lineup_title") or "").strip() or (
                        current_planner_event.get("title") if current_planner_event else "Spieltag"
                    )
                    all_pids = [int(p) for t in teams_payload for p in t.get("players", [])]
                    rating_objs = _rating_objects(ratings, all_pids, lock_rating_type)
                    g_forecast = compute_glicko_forecast(teams_payload, rating_objs, lock_rating_type)
                    curr_user = get_current_user()
                    acc_conn = get_accounts_connection()
                    try:
                        lock_match_lineup(
                            acc_conn,
                            match_date=lock_date,
                            pitch=lock_pitch,
                            num_teams=lock_num_teams,
                            rating_type=lock_rating_type,
                            kickoff_at=kickoff_at,
                            teams=teams_payload,
                            glicko_forecast=g_forecast,
                            planner_event_id=planner_ev_id,
                            title=lock_title,
                            created_by_user_id=curr_user["id"] if curr_user else None,
                        )
                    finally:
                        acc_conn.close()
                    success = f"Teams für den {lock_date} ({lock_time} Uhr) eingeloggt! Mitglieder können jetzt abstimmen."
                except (ValueError, TypeError) as exc:
                    error = str(exc)

            elif action == "unlock_lineup":
                raw_lid = request.form.get("lineup_id")
                if raw_lid and str(raw_lid).isdigit():
                    acc_conn = get_accounts_connection()
                    try:
                        unlock_match_lineup(acc_conn, int(raw_lid))
                    finally:
                        acc_conn.close()
                    success = "Eingeloggte Teams wurden entsperrt."

        match_date = imported_planner_date or request.form.get("date", request.args.get("date", request.form.get("parsed_match_date", get_cologne_date_str())))
        if parse_result and parse_result.get("match_date"):
            match_date = parse_result["match_date"]

        team_a = _get_prefilled_team_ids(request.form, "team_a", players) if request.method == "POST" and action in ("save", "create_player") else []
        team_b = _get_prefilled_team_ids(request.form, "team_b", players) if request.method == "POST" and action in ("save", "create_player") else []
        try:
            external_a = int(request.form.get("external_a", "0") or 0) if request.method == "POST" and action in ("save", "create_player") else 0
            external_b = int(request.form.get("external_b", "0") or 0) if request.method == "POST" and action in ("save", "create_player") else 0
        except (ValueError, TypeError):
            external_a, external_b = 0, 0
        goals_a = request.form.get("goals_a")
        if goals_a is None or goals_a == "":
            parsed_ga = request.form.get("parsed_goals_a")
            if parsed_ga not in (None, ""):
                goals_a = str(parsed_ga)
            elif parse_result and parse_result.get("goals_a") is not None:
                goals_a = str(parse_result["goals_a"])
            else:
                goals_a = "0"

        goals_b = request.form.get("goals_b")
        if goals_b is None or goals_b == "":
            parsed_gb = request.form.get("parsed_goals_b")
            if parsed_gb not in (None, ""):
                goals_b = str(parsed_gb)
            elif parse_result and parse_result.get("goals_b") is not None:
                goals_b = str(parse_result["goals_b"])
            else:
                goals_b = "0"

        if parse_result and parse_result.get("kind") == "match" and not team_a and not team_b:
            team_a = parse_result.get("team_a_ids", [])
            team_b = parse_result.get("team_b_ids", [])
            external_a = parse_result.get("external_a", 0)
            external_b = parse_result.get("external_b", 0)

        p_stats = get_player_stats(connection)
        calibrated_priors = get_player_calibrated_priors(connection)
        for pid, pdata in players.items():
            tot_g = p_stats.get(pid, {}).get("total", {}).get("games", 0)
            p_prior = calibrated_priors.get(pid, {}).get("total") if isinstance(calibrated_priors.get(pid), dict) else None
            p_thresh = p_prior.get("threshold", 15) if (p_prior and isinstance(p_prior, dict)) else 15
            is_cal = (pid in calibrated_priors) or (tot_g >= p_thresh)
            pdata["is_calibrated"] = is_cal
            pdata["is_provisional"] = not is_cal
            pdata["calibration_threshold"] = p_thresh
            pdata["calibration_progress"] = min(tot_g, p_thresh)

        player_names = {}
        for pid, data in players.items():
            pname = data["aliases"][0] if data["aliases"] else f"Player {pid}"
            player_names[pid] = pname
            player_names[str(pid)] = pname
        player_search_data = [{"id": pid, "name": player_names[pid], "positions": data.get("positions", [])} for pid, data in players.items()]

        p_conn = get_planner_connection()
        try:
            planner_events = get_planner_events_for_import(p_conn)
        finally:
            p_conn.close()

        next_id = next_match_id(connection, match_date)

        curr_user = get_current_user()
        can_see_glicko = has_tier(Tier.GLICKO_USER)
        locked_lineup = None
        acc_conn = get_accounts_connection()
        try:
            raw_locked = get_active_locked_lineup(acc_conn)
            if raw_locked:
                locked_lineup = build_lineup_betting_summary(
                    acc_conn,
                    raw_locked,
                    current_user_id=curr_user["id"] if curr_user else None,
                )
                if not can_see_glicko:
                    locked_lineup = strip_glicko_from_lineup_summary(locked_lineup)
        finally:
            acc_conn.close()

        result_ratings_map = {}
        if can_see_glicko and result and result.get("teams"):
            all_res_pids = [int(p) for t in result["teams"] for p in t.get("players", [])]
            r_objs = _rating_objects(ratings, all_res_pids, rating_type)
            for pid, r_dict in r_objs.items():
                ro = r_dict[rating_type]
                result_ratings_map[str(pid)] = {"rating": float(ro.rating), "rd": float(ro.rd)}

        if locked_lineup and not team_a and not team_b and action not in ("save", "create_player"):
            if locked_lineup["num_teams"] == 2 and len(locked_lineup["teams"]) >= 2:
                team_a = [int(p) for p in locked_lineup["teams"][0].get("players", []) if int(p) in players]
                team_b = [int(p) for p in locked_lineup["teams"][1].get("players", []) if int(p) in players]
            if locked_lineup.get("match_date"):
                match_date = locked_lineup["match_date"]
                next_id = next_match_id(connection, match_date)
            if locked_lineup.get("pitch") in ("box", "hf"):
                pitch = locked_lineup["pitch"]

        is_tournament_form = bool(locked_lineup and int(locked_lineup.get("num_teams") or 2) >= 3)

        return render_template(
            "match_center.html",
            players=players,
            player_names=player_names,
            ratings=ratings,
            selected_ids=selected_ids,
            result=result,
            result_ratings_map=result_ratings_map,
            locked_lineup=locked_lineup,
            is_tournament=is_tournament_form,
            mode=mode,
            pitch=pitch,
            num_teams=num_teams,
            rotate_pairs=rotate_pairs,
            include_gk=include_gk,
            seed=seed,
            match_date=match_date,
            next_match_id=next_id,
            team_a=team_a,
            team_b=team_b,
            external_a=external_a,
            external_b=external_b,
            goals_a=goals_a,
            goals_b=goals_b,
            success=success,
            error=error,
            parse_result=parse_result,
            parse_error=parse_error,
            parser_success=parser_success,
            calibration_message=calibration_message,
            calibration_levels=CALIBRATION_LEVELS,
            certainty_levels=CERTAINTY_LEVELS,
            player_search_data=player_search_data,
            planner_events=planner_events,
            current_planner_event=current_planner_event,
            active_engine="glicko",
        )
    finally:
        connection.close()


@match_center_bp.route("/api/match-center/lineups/<int:lineup_id>/bet", methods=["POST"])
@require_tier(Tier.USER)
def api_cast_lineup_bet(lineup_id: int):
    user = get_current_user()
    if not user:
        return jsonify({"success": False, "error": "Bitte melde dich an, um zu tippen."}), 401

    data = request.get_json(silent=True) or request.form
    acc_conn = get_accounts_connection()
    try:
        cast_match_bet(
            acc_conn,
            lineup_id,
            user["id"],
            prob_a=data.get("prob_a"),
            prob_draw=data.get("prob_draw"),
            prob_b=data.get("prob_b"),
            tournament_ranks=data.get("tournament_ranks"),
            tournament_probs=data.get("tournament_probs"),
        )
        from scripts.accounts.betting import get_lineup_by_id
        lineup = get_lineup_by_id(acc_conn, lineup_id)
        summary = build_lineup_betting_summary(acc_conn, lineup, current_user_id=user["id"])
        if not has_tier(Tier.GLICKO_USER):
            summary = strip_glicko_from_lineup_summary(summary)
        return jsonify({"success": True, "summary": summary})
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    finally:
        acc_conn.close()
