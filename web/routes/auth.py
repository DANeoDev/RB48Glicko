"""Authentication, email verification, psychology test gating, and Webmaster view switching."""

from datetime import datetime, timezone
from pathlib import Path
import time
from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from scripts.accounts.auth import (
    authenticate,
    generate_verification_token,
    register_user,
    verify_email_token,
    verify_user_email,
)
from scripts.accounts.database import (
    approve_player_link,
    approve_user,
    backup_and_delete_user,
    clear_all_webmaster_notifications,
    create_feedback_entry,
    delete_feedback_entry,
    delete_webmaster_notification,
    get_accounts_connection,
    get_all_feedback,
    mark_email_verified,
    get_all_users,
    get_feedback_counts,
    get_unseen_webmaster_notifications_count,
    get_user_authored_noise_bubbles,
    get_user_by_email,
    get_user_by_id,
    get_webmaster_notifications,
    link_user_to_player,
    mark_webmaster_notifications_seen,
    record_webmaster_notification,
    record_match_mvp_votes,
    reject_player_link,
    request_player_link,
    resolve_or_create_mvp_voter_user_id,
    set_user_access_level,
    set_user_persona,
    unlink_player,
    update_feedback_status,
    update_user_password,
    update_user_profile,
    get_all_matches_mvp_summaries,
)
from scripts.accounts.psychology import (
    evaluate_psychology_submission,
    get_imp_questions,
    get_psychology_personas,
)
from scripts.database.database import get_connection as get_main_connection
from scripts.database.db_matches import (
    get_all_match_players,
    get_box_session_matches,
    get_matches,
    natural_match_sort_key,
)
from scripts.database.db_players import (
    get_players,
    set_player_positions,
    add_alias,
    set_primary_alias,
    update_alias,
    delete_alias,
    get_player_aliases,
    get_alias_lookup,
)
from scripts.planner.database import (
    get_all_events,
    get_attendance_logs,
    get_attendance_logs_count,
    get_planner_connection,
    update_user_attendee_names,
)
from scripts.analysis.achievements import get_all_achievements_overview
from web.services.cache import get_cached_stats_data, invalidate_stats_cache
from web.services.email_service import is_smtp_configured, send_verification_email
from web.services.translations import get_current_lang
from web.services.security import (
    Tier,
    TIER_BY_NAME,
    get_actual_tier,
    get_current_user,
    get_effective_attendance_name,
    require_tier,
    require_webmaster,
)

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    """Register a new user and dispatch email verification."""
    if request.method == "POST":
        username = request.form.get("username", "")
        email = request.form.get("email", "")
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if password != confirm_password:
            return render_template("register.html", error="Passwords do not match."), 400

        user_id, error = register_user(username, email, password)
        if error:
            return render_template("register.html", error=error), 400

        token = generate_verification_token(user_id, email)
        verification_url = url_for("auth.verify_email", token=token, _external=True)
        send_verification_email(email, username, verification_url)

        dev_url = verification_url if not is_smtp_configured() else None
        return render_template("verification_sent.html", email=email, dev_verification_url=dev_url)

    return render_template("register.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate user credentials and start a session."""
    if request.method == "POST":
        login_input = request.form.get("login", "")
        password = request.form.get("password", "")
        user = authenticate(login_input, password)
        if not user:
            return render_template("login.html", error="Invalid username/email or password."), 401

        session.permanent = True
        session["user_id"] = user["id"]
        session.pop("simulated_tier", None)

        if not user["email_verified"]:
            return render_template("verification_required.html", user=user)

        if user["role"] == "user" and not user["is_approved"]:
            return render_template("pending_approval.html", user=user)

        next_url = request.args.get("next") or url_for("stats.home")
        return redirect(next_url)

    return render_template("login.html")


@auth_bp.route("/logout")
def logout():
    """Clear session and log user out."""
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("stats.home"))


@auth_bp.route("/verify-email/<token>")
def verify_email(token):
    """Verify account email via secure HMAC token."""
    success, msg = verify_user_email(token)
    if not success:
        return render_template("verify_result.html", success=False, error=msg)

    payload, _ = verify_email_token(token)
    user_id = payload.get("user_id") if payload else None
    user = None
    if user_id:
        conn = get_accounts_connection()
        try:
            user = get_user_by_id(conn, user_id)
            if user:
                session.permanent = True
                session["user_id"] = user["id"]
                session.pop("simulated_tier", None)
        finally:
            conn.close()

    return render_template("verify_result.html", success=True, user=user)


@auth_bp.route("/resend-verification", methods=["GET", "POST"])
def resend_verification():
    """Resend email verification token."""
    email = request.form.get("email", "").strip() or request.args.get("email", "").strip()
    if email:
        connection = get_accounts_connection()
        try:
            user = get_user_by_email(connection, email)
        finally:
            connection.close()

        if user and not user["email_verified"]:
            token = generate_verification_token(user["id"], user["email"])
            verification_url = url_for("auth.verify_email", token=token, _external=True)
            send_verification_email(user["email"], user["username"], verification_url)

    return render_template("verification_sent.html", email=email, resend=True)


@auth_bp.route("/glicko-test", methods=["GET", "POST"])
@require_tier(Tier.USER)
def glicko_test():
    """Glicko sportsmanship and personality assessment (Jagged Alliance 2 I.M.P. style)."""
    user = get_current_user()
    step = request.args.get("step", "intro")
    lang = get_current_lang()
    questions = get_imp_questions(lang)
    personas = get_psychology_personas(lang)

    # If POST -> evaluate questionnaire
    if request.method == "POST":
        persona, scores = evaluate_psychology_submission(request.form, lang=lang)
        now_str = datetime.now(timezone.utc).isoformat(timespec="seconds")

        conn = get_accounts_connection()
        try:
            set_user_persona(conn, user["id"], persona["key"], persona["passed"], now_str)
        finally:
            conn.close()

        if persona["passed"]:
            flash(f"Assessment Passed! You have been certified as: {persona['title']}.", "success")
        else:
            flash(f"Assessment Inconclusive: Assigned archetype '{persona['title']}'. Glicko clearance denied.", "warning")

        status_code = 200 if persona["passed"] else 400
        return render_template(
            "psychology_test.html",
            stage="result",
            persona=persona,
            scores=scores,
            user=user,
            questions=questions,
        ), status_code

    # If GET and user already has an assigned persona and didn't request a retake/assessment step
    if user.get("psychology_persona") and step == "intro":
        existing_persona = personas.get(user["psychology_persona"], personas["legend"])
        return render_template(
            "psychology_test.html",
            stage="result",
            persona=existing_persona,
            scores={},
            user=user,
            questions=questions,
            existing=True,
        )

    # Render intro or questionnaire assessment
    return render_template(
        "psychology_test.html",
        stage="assessment" if step == "assessment" else "intro",
        questions=questions,
        user=user,
    )


@auth_bp.route("/switch-view", methods=["POST"])
@require_webmaster
def switch_view():
    """Simulate different tier access levels for Webmaster testing."""
    target_mode = request.form.get("view_mode", "").lower()

    if target_mode == "reset":
        session.pop("simulated_tier", None)
        flash("View mode reset to actual Webmaster permissions.", "info")
    elif target_mode in TIER_BY_NAME:
        session["simulated_tier"] = target_mode
        flash(f"Simulating view mode: {target_mode.replace('_', ' ').title()}", "info")
    else:
        flash("Invalid view mode requested.", "danger")

    redirect_target = request.form.get("redirect_to") or request.referrer or url_for("stats.home")
    return redirect(redirect_target)


@auth_bp.route("/admin/users")
@require_webmaster
def admin_users(default_tab="users"):
    """User management dashboard to review and approve registrations, player links, and aliases."""
    curr_user = get_current_user()
    active_tab = request.args.get("tab", default_tab).strip().lower()
    if active_tab not in ("users", "mvp", "aliases", "achievements"):
        active_tab = "users"
    connection = get_accounts_connection()
    main_conn = get_main_connection()
    try:
        users = [dict(row) for row in get_all_users(connection)]
        for u in users:
            u["actual_tier"] = get_actual_tier(u).name.lower()
            if not u.get("email_verified"):
                token = generate_verification_token(u["id"], u["email"])
                u["verification_url"] = url_for("auth.verify_email", token=token, _external=True)
        players = get_players(main_conn)
        matches = get_matches(main_conn)
        all_match_players = get_all_match_players(main_conn)
        notifications = get_webmaster_notifications(connection, curr_user["id"], limit=40)
        unseen_notifications_count = get_unseen_webmaster_notifications_count(connection, curr_user["id"])
        mvp_match_summaries = get_all_matches_mvp_summaries(connection, players_dict=players, matches_dict=matches)

        date_box_groups = {}
        non_box_matches = []
        for m in matches.values():
            if str(m.get("pitch", "")).lower() == "box":
                date_box_groups.setdefault(m.get("date", ""), []).append(m)
            else:
                non_box_matches.append(m)

        mvp_votable_sessions = []
        for m_date, session_list in date_box_groups.items():
            sorted_sess = sorted(session_list, key=natural_match_sort_key)
            canonical_id = sorted_sess[-1]["match_id"]
            session_mids = [m["match_id"] for m in sorted_sess]
            participant_ids = sorted({
                int(p["player_id"])
                for mid in session_mids
                for p in all_match_players.get(mid, [])
            })
            if len(sorted_sess) > 1:
                label = f"Box-Abend {m_date} ({', '.join(session_mids)})"
            else:
                label = f"{canonical_id} — {sorted_sess[-1].get('pitch', '').upper()} ({m_date})"
            mvp_votable_sessions.append({
                "match_id": canonical_id,
                "date": m_date,
                "pitch": str(sorted_sess[-1].get("pitch", "")).lower(),
                "is_box_session": True,
                "session_mids": session_mids,
                "participant_ids": participant_ids,
                "label": label,
            })

        for m in non_box_matches:
            mid = m["match_id"]
            m_date = m.get("date", "")
            participant_ids = sorted({int(p["player_id"]) for p in all_match_players.get(mid, [])})
            mvp_votable_sessions.append({
                "match_id": mid,
                "date": m_date,
                "pitch": str(m.get("pitch", "")).lower(),
                "is_box_session": False,
                "session_mids": [mid],
                "participant_ids": participant_ids,
                "label": f"{mid} — {str(m.get('pitch', '')).upper()} ({m_date})",
            })

        mvp_votable_sessions.sort(key=lambda s: (s["date"], natural_match_sort_key(s)), reverse=True)

        players_list = []
        for pid, pdata in players.items():
            primary_name = pdata["aliases"][0] if pdata["aliases"] else f"Player {pid}"
            players_list.append({
                "player_id": pid,
                "name": primary_name,
                "aliases": pdata.get("aliases", []),
                "aliases_count": len(pdata.get("aliases", [])),
                "other_aliases": pdata.get("aliases", [])[1:] if len(pdata.get("aliases", [])) > 1 else [],
                "positions": pdata.get("positions", []),
            })
        players_list.sort(key=lambda p: p["name"].lower())

        achievements_overview = []
        if active_tab == "achievements":
            cached_stats = get_cached_stats_data(main_conn)
            historical_snapshots = cached_stats.get("historical_snapshots") if cached_stats else None
            achievements_overview = get_all_achievements_overview(
                main_conn,
                accounts_connection=connection,
                historical_snapshots=historical_snapshots,
            )

        return render_template(
            "admin_users.html",
            active_tab=active_tab,
            users=users,
            players=players,
            players_list=players_list,
            notifications=notifications,
            unseen_notifications_count=unseen_notifications_count,
            mvp_match_summaries=mvp_match_summaries,
            mvp_votable_sessions=mvp_votable_sessions,
            achievements_overview=achievements_overview,
        )
    finally:
        connection.close()
        main_conn.close()


@auth_bp.route("/admin/mvp-votes/add", methods=["POST"])
@require_webmaster
def admin_add_mvp_vote():
    """Webmaster endpoint to manually record or update an MVP ballot on behalf of a player."""
    match_id = (request.form.get("match_id") or "").strip()
    voter_player_id = request.form.get("voter_player_id", type=int)
    rank1_id = request.form.get("rank1_player_id", type=int)
    rank2_id = request.form.get("rank2_player_id", type=int)
    rank3_id = request.form.get("rank3_player_id", type=int)

    if not match_id or not voter_player_id or not rank1_id:
        flash("Bitte Match, Wähler und mindestens 1. Platz (Gold) angeben.", "danger")
        return redirect(url_for("auth.admin_users", tab="mvp"))

    voted_player_ids = [pid for pid in (rank1_id, rank2_id, rank3_id) if pid is not None and pid > 0]
    if not voted_player_ids:
        flash("Bitte mindestens einen gültigen Spieler für den 1. Platz wählen.", "danger")
        return redirect(url_for("auth.admin_users", tab="mvp"))

    if len(voted_player_ids) != len(set(voted_player_ids)):
        flash("Die Stimmen müssen an verschiedene Spieler vergeben werden.", "danger")
        return redirect(url_for("auth.admin_users", tab="mvp"))

    if voter_player_id in voted_player_ids:
        flash("Ein Spieler darf sich nicht selbst zum MVP wählen.", "danger")
        return redirect(url_for("auth.admin_users", tab="mvp"))

    main_conn = get_main_connection()
    connection = get_accounts_connection()
    try:
        matches = get_matches(main_conn)
        match = matches.get(match_id)
        if not match:
            flash(f"Match '{match_id}' wurde nicht gefunden.", "danger")
            return redirect(url_for("auth.admin_users", tab="mvp"))

        players = get_players(main_conn)
        if voter_player_id not in players:
            flash("Der ausgewählte Wähler existiert nicht in der Datenbank.", "danger")
            return redirect(url_for("auth.admin_users", tab="mvp"))
        for pid in voted_player_ids:
            if pid not in players:
                flash(f"Ausgewählter Spieler (#{pid}) existiert nicht in der Datenbank.", "danger")
                return redirect(url_for("auth.admin_users", tab="mvp"))

        is_box = str(match.get("pitch", "")).lower() == "box"
        box_matches = get_box_session_matches(matches, match_id) if is_box else [match]
        canonical_match_id = box_matches[-1]["match_id"] if box_matches else match_id
        session_mids = [m["match_id"] for m in box_matches] if box_matches else [match_id]

        voter_aliases = players[voter_player_id].get("aliases", [])
        voter_user_id = resolve_or_create_mvp_voter_user_id(connection, voter_player_id, voter_aliases)
        record_match_mvp_votes(
            connection,
            canonical_match_id,
            voter_user_id,
            voted_player_ids,
            session_match_ids=session_mids,
        )
        invalidate_stats_cache()
        flash(f"MVP-Stimmzettel für Match '{canonical_match_id}' wurde erfolgreich gespeichert.", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    finally:
        connection.close()
        main_conn.close()

    return redirect(url_for("auth.admin_users", tab="mvp"))


@auth_bp.route("/admin/player-aliases")
@require_webmaster
def admin_player_aliases():
    """Direct route to the Aliases tab in User Management dashboard."""
    return admin_users(default_tab="aliases")


@auth_bp.route("/admin/players/<int:player_id>/aliases", methods=["GET", "POST"])
@require_webmaster
def manage_player_aliases(player_id):
    """Webmaster endpoint to retrieve, add, rename, delete, and set primary aliases for a player."""
    main_conn = get_main_connection()
    try:
        if request.method == "GET":
            aliases = get_player_aliases(main_conn, player_id)
            return jsonify({
                "success": True,
                "player_id": player_id,
                "aliases": aliases,
            })

        is_xhr = request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.is_json
        req_data = (request.get_json(silent=True) or {}) if request.is_json else request.form
        action = req_data.get("action")

        if action == "add":
            alias = (req_data.get("alias") or "").strip()
            set_primary = str(req_data.get("set_primary", "")).lower() in ("true", "1", "yes", "on")
            if not alias:
                raise ValueError("Alias-Name darf nicht leer sein.")
            alias_lookup = get_alias_lookup(main_conn)
            if alias in alias_lookup:
                existing_pid = alias_lookup[alias]
                if existing_pid == player_id:
                    raise ValueError(f"Alias '{alias}' existiert bereits für diesen Spieler.")
                else:
                    raise ValueError(f"Alias '{alias}' wird bereits von Spieler #{existing_pid} verwendet.")
            add_alias(main_conn, alias, player_id, is_primary=set_primary)
            main_conn.commit()
            invalidate_stats_cache()
            msg = f"Alias '{alias}' erfolgreich hinzugefügt."

        elif action == "set_primary":
            primary_alias = (req_data.get("primary_alias") or req_data.get("alias") or "").strip()
            if not primary_alias:
                raise ValueError("Hauptalias muss angegeben werden.")
            set_primary_alias(main_conn, player_id, primary_alias)
            invalidate_stats_cache()
            msg = f"'{primary_alias}' als Hauptalias festgelegt."

        elif action == "edit":
            old_alias = (req_data.get("old_alias") or "").strip()
            new_alias = (req_data.get("new_alias") or "").strip()
            if not old_alias or not new_alias:
                raise ValueError("Alter und neuer Alias müssen angegeben werden.")
            update_alias(main_conn, old_alias, new_alias)
            invalidate_stats_cache()
            msg = f"Alias '{old_alias}' zu '{new_alias}' umbenannt."

        elif action == "delete":
            alias_to_delete = (req_data.get("alias") or "").strip()
            if not alias_to_delete:
                raise ValueError("Zu löschender Alias muss angegeben werden.")
            delete_alias(main_conn, alias_to_delete)
            invalidate_stats_cache()
            msg = f"Alias '{alias_to_delete}' erfolgreich gelöscht."

        else:
            raise ValueError(f"Unbekannte Aktion '{action}'.")

        updated_aliases = get_player_aliases(main_conn, player_id)

        if is_xhr:
            return jsonify({
                "success": True,
                "message": msg,
                "player_id": player_id,
                "aliases": updated_aliases,
            })
        flash(msg, "success")
        return redirect(url_for("auth.admin_users", tab="aliases"))

    except Exception as exc:
        err = str(exc)
        if request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.is_json:
            return jsonify({"success": False, "error": err}), 400
        flash(err, "danger")
        return redirect(url_for("auth.admin_users", tab="aliases"))
    finally:
        main_conn.close()


@auth_bp.route("/admin/mvp-logs")
@require_webmaster
def admin_mvp_logs():
    """Direct route to the MVP-Logs tab in User Management dashboard."""
    return admin_users(default_tab="mvp")


@auth_bp.route("/admin/achievements")
@require_webmaster
def admin_achievements():
    """Direct route to the Achievements Overview tab in User Management dashboard."""
    return admin_users(default_tab="achievements")


@auth_bp.route("/admin/attendance-logs")
@require_tier(Tier.ADMIN)
def admin_attendance_logs():
    """Admin & Webmaster audit log dashboard showing attendee registrations and cancellations."""
    p_conn = get_planner_connection()
    try:
        page = max(1, request.args.get("page", 1, type=int))
        per_page = 40
        offset = (page - 1) * per_page
        action_filter = request.args.get("action", "").strip().lower() or None
        if action_filter not in ("registered", "cancelled", "declined"):
            action_filter = None

        event_id_filter = request.args.get("event_id", type=int)

        raw_logs = get_attendance_logs(p_conn, limit=per_page, offset=offset, event_id=event_id_filter, action=action_filter)
        total_logs = get_attendance_logs_count(p_conn, event_id=event_id_filter, action=action_filter)
        total_pages = max(1, (total_logs + per_page - 1) // per_page)

        reg_count = get_attendance_logs_count(p_conn, event_id=event_id_filter, action="registered")
        cancel_count = get_attendance_logs_count(p_conn, event_id=event_id_filter, action="cancelled")
        decline_count = get_attendance_logs_count(p_conn, event_id=event_id_filter, action="declined")

        # Fetch all events for the filter dropdown
        raw_events = get_all_events(p_conn)
        events_list = []
        selected_event_title = None
        for ev in raw_events:
            ev_dict = dict(ev)
            custom = f" ({ev_dict['title']})" if ev_dict.get("title") else ""
            title = f"{ev_dict.get('event_date', '')} · {ev_dict.get('pitch', '').upper()}{custom}"
            ev_dict["display_title"] = title
            events_list.append(ev_dict)
            if event_id_filter and ev_dict["id"] == event_id_filter:
                selected_event_title = title

        logs = []
        for row in raw_logs:
            r = dict(row)
            try:
                dt = datetime.fromisoformat(r["created_at"])
                r["formatted_time"] = dt.strftime("%d.%m.%Y %H:%M:%S")
            except Exception:
                r["formatted_time"] = r["created_at"]
            logs.append(r)

        return render_template(
            "admin_attendance_log.html",
            logs=logs,
            page=page,
            total_pages=total_pages,
            total_logs=total_logs,
            action_filter=action_filter or "",
            event_id_filter=event_id_filter,
            selected_event_title=selected_event_title,
            events_list=events_list,
            reg_count=reg_count,
            cancel_count=cancel_count,
            decline_count=decline_count,
        )
    finally:
        p_conn.close()


@auth_bp.route("/admin/player-positions", methods=["GET", "POST"])
@require_webmaster
def admin_player_positions():
    """Webmaster tool: View and update player positions for all players in the database."""
    main_conn = get_main_connection()
    try:
        if request.method == "POST":
            if request.is_json:
                data = request.get_json(silent=True) or {}
                player_id = data.get("player_id")
                positions = data.get("positions", [])
                primary_position = data.get("primary_position")
            else:
                player_id = request.form.get("player_id", type=int)
                positions = request.form.getlist("positions")
                primary_position = request.form.get("primary_position")

            if not player_id:
                if request.is_json:
                    return jsonify({"success": False, "error": "Invalid player ID."}), 400
                flash("Invalid player ID.", "danger")
                return redirect(url_for("auth.admin_player_positions"))

            set_player_positions(main_conn, player_id, positions, primary_position)
            invalidate_stats_cache()

            if request.is_json:
                return jsonify({
                    "success": True,
                    "player_id": player_id,
                    "positions": positions,
                    "primary_position": primary_position,
                })
            flash("Player positions updated successfully.", "success")
            return redirect(url_for("auth.admin_player_positions"))

        # GET: List all players with their positions
        raw_players = get_players(main_conn)
        player_list = []
        for pid, pdata in raw_players.items():
            name = pdata["aliases"][0] if pdata["aliases"] else f"Player {pid}"
            clean_positions = [pos.replace("*", "").strip().upper() for pos in pdata.get("positions", [])]
            primary_position = next((pos.replace("*", "").strip().upper() for pos in pdata.get("positions", []) if "*" in pos), "")
            player_list.append({
                "player_id": pid,
                "name": name,
                "aliases": pdata.get("aliases", []),
                "raw_positions": pdata.get("positions", []),
                "clean_positions": clean_positions,
                "primary_position": primary_position,
            })

        player_list.sort(key=lambda p: p["name"].lower())

        return render_template(
            "admin_player_positions.html",
            players=player_list,
        )
    finally:
        main_conn.close()


@auth_bp.route("/admin/notifications/mark-read", methods=["POST"])
@require_webmaster
def mark_notifications_read():
    """Mark all unread webmaster notifications as read."""
    curr_user = get_current_user()
    connection = get_accounts_connection()
    try:
        mark_webmaster_notifications_seen(connection, curr_user["id"])
        flash("Alle Benachrichtigungen wurden als gelesen markiert.", "success")
    finally:
        connection.close()
    return redirect(url_for("auth.admin_users"))


@auth_bp.route("/admin/notifications/<int:notification_id>/delete", methods=["POST"])
@require_webmaster
def delete_notification_route(notification_id):
    """Delete a single webmaster notification."""
    connection = get_accounts_connection()
    try:
        delete_webmaster_notification(connection, notification_id)
        flash("Benachrichtigung gelöscht.", "info")
    finally:
        connection.close()
    return redirect(url_for("auth.admin_users"))


@auth_bp.route("/admin/notifications/clear-all", methods=["POST"])
@require_webmaster
def clear_all_notifications_route():
    """Delete all webmaster notifications."""
    connection = get_accounts_connection()
    try:
        clear_all_webmaster_notifications(connection)
        flash("Alle Benachrichtigungen wurden gelöscht.", "info")
    finally:
        connection.close()
    return redirect(url_for("auth.admin_users"))


@auth_bp.route("/admin/users/<int:user_id>/approval", methods=["POST"])
@require_webmaster
def toggle_approval(user_id):
    """Toggle manual Webmaster approval for an account."""
    action = request.form.get("action", "approve")
    connection = get_accounts_connection()
    try:
        user = get_user_by_id(connection, user_id)
        if not user:
            flash("User not found.", "danger")
            return redirect(url_for("auth.admin_users"))

        if action == "approve":
            approve_user(connection, user_id, approved=True)
            record_webmaster_notification(
                connection,
                "status_changed",
                user_id,
                user["username"],
                "Mitgliedschaft freigegeben",
            )
            flash(f"Account '{user['username']}' has been approved.", "success")
        else:
            approve_user(connection, user_id, approved=False)
            record_webmaster_notification(
                connection,
                "status_changed",
                user_id,
                user["username"],
                "Mitgliedschaft widerrufen",
            )
            flash(f"Approval for '{user['username']}' has been revoked.", "warning")
        return redirect(url_for("auth.admin_users"))
    finally:
        connection.close()


@auth_bp.route("/admin/users/<int:user_id>/verify-email-manual", methods=["POST"])
@require_webmaster
def verify_email_manual(user_id):
    """Manually mark a user's email as verified as Webmaster."""
    connection = get_accounts_connection()
    try:
        user = get_user_by_id(connection, user_id)
        if not user:
            flash("User not found.", "danger")
            return redirect(url_for("auth.admin_users"))

        mark_email_verified(connection, user_id)
        record_webmaster_notification(
            connection,
            "status_changed",
            user_id,
            user["username"],
            "E-Mail manuell durch Webmaster verifiziert",
        )
        flash(f"E-Mail-Adresse für '{user['username']}' wurde manuell als verifiziert markiert.", "success")
        return redirect(url_for("auth.admin_users"))
    finally:
        connection.close()


@auth_bp.route("/admin/users/<int:user_id>/player-link", methods=["POST"])
@require_webmaster
def handle_player_link(user_id):
    """Approve, reject, or unlink a requested player profile connection."""
    action = request.form.get("action", "approve")
    connection = get_accounts_connection()
    try:
        user = get_user_by_id(connection, user_id)
        if not user:
            flash("User not found.", "danger")
            return redirect(url_for("auth.admin_users"))

        if action == "approve":
            approve_player_link(connection, user_id)
            record_webmaster_notification(
                connection,
                "player_link_changed",
                user_id,
                user["username"],
                "Spielerprofil-Verknüpfung bestätigt",
            )
            flash(f"Approved player profile connection for '{user['username']}'.", "success")
        elif action == "unlink":
            unlink_player(connection, user_id)
            record_webmaster_notification(
                connection,
                "player_link_changed",
                user_id,
                user["username"],
                "Spielerprofil-Verknüpfung getrennt",
            )
            flash(f"Unlinked player profile connection for '{user['username']}'.", "info")
        else:
            reject_player_link(connection, user_id)
            record_webmaster_notification(
                connection,
                "player_link_changed",
                user_id,
                user["username"],
                "Spielerprofil-Anfrage abgelehnt",
            )
            flash(f"Rejected player link request for '{user['username']}'.", "info")

        if action in ("approve", "unlink"):
            updated_user = get_user_by_id(connection, user_id)
            eff_name = get_effective_attendance_name(updated_user)
            if eff_name:
                p_conn = get_planner_connection()
                try:
                    update_user_attendee_names(p_conn, user_id, eff_name)
                finally:
                    p_conn.close()

        return redirect(url_for("auth.admin_users"))
    finally:
        connection.close()


@auth_bp.route("/admin/users/<int:user_id>/assign-player", methods=["POST"])
@require_webmaster
def assign_player_link(user_id):
    """Directly assign or clear player profile connection for a user."""
    player_id_raw = request.form.get("player_id", "").strip()
    player_id = int(player_id_raw) if player_id_raw.isdigit() and int(player_id_raw) > 0 else None
    connection = get_accounts_connection()
    try:
        user = get_user_by_id(connection, user_id)
        if not user:
            flash("User not found.", "danger")
            return redirect(url_for("auth.admin_users"))

        if player_id:
            link_user_to_player(connection, user_id, player_id)
            record_webmaster_notification(
                connection,
                "player_link_changed",
                user_id,
                user["username"],
                f"Spieler #{player_id} zugewiesen",
            )
            flash(f"Linked '{user['username']}' to player profile #{player_id}.", "success")
        else:
            unlink_player(connection, user_id)
            record_webmaster_notification(
                connection,
                "player_link_changed",
                user_id,
                user["username"],
                "Spielerprofil-Verknüpfung entfernt",
            )
            flash(f"Unlinked player profile for '{user['username']}'.", "info")

        updated_user = get_user_by_id(connection, user_id)
        eff_name = get_effective_attendance_name(updated_user)
        if eff_name:
            p_conn = get_planner_connection()
            try:
                update_user_attendee_names(p_conn, user_id, eff_name)
            finally:
                p_conn.close()

        return redirect(url_for("auth.admin_users"))
    finally:
        connection.close()


@auth_bp.route("/admin/users/<int:user_id>/access-level", methods=["POST"])
@require_webmaster
def update_access_level(user_id):
    """Change the access level/tier of a user account."""
    new_tier = request.form.get("access_level", "").strip().lower()
    curr_user = get_current_user()
    if curr_user and curr_user["id"] == user_id and new_tier != "webmaster":
        flash("You cannot demote your own active Webmaster account.", "danger")
        return redirect(url_for("auth.admin_users"))

    valid_tiers = ("visitor", "user", "glicko_user", "admin", "webmaster")
    if new_tier not in valid_tiers:
        flash("Invalid access level selected.", "danger")
        return redirect(url_for("auth.admin_users"))

    connection = get_accounts_connection()
    try:
        user = get_user_by_id(connection, user_id)
        if not user:
            flash("User not found.", "danger")
            return redirect(url_for("auth.admin_users"))

        set_user_access_level(connection, user_id, new_tier)
        record_webmaster_notification(
            connection,
            "status_changed",
            user_id,
            user["username"],
            f"Zugriffslevel geändert auf {new_tier.replace('_', ' ').title()}",
        )
        flash(f"Access level for '{user['username']}' changed to {new_tier.replace('_', ' ').title()}.", "success")
        return redirect(url_for("auth.admin_users"))
    finally:
        connection.close()


@auth_bp.route("/settings")
@require_tier(Tier.USER)
def settings():
    """Profile & account settings page."""
    user = get_current_user()
    main_conn = get_main_connection()
    accounts_conn = get_accounts_connection()
    try:
        players = get_players(main_conn)
        authored_bubbles = get_user_authored_noise_bubbles(accounts_conn, user["id"])
    finally:
        main_conn.close()
        accounts_conn.close()

    linked_player_positions = []
    linked_player_primary = ""
    default_attendance_name = user.get("username", "")
    if user.get("player_id") and user["player_id"] in players:
        raw_pos = players[user["player_id"]].get("positions", [])
        linked_player_positions = [pos.replace("*", "").strip().upper() for pos in raw_pos]
        linked_player_primary = next((pos.replace("*", "").strip().upper() for pos in raw_pos if "*" in pos), "")
        p_aliases = players[user["player_id"]].get("aliases", [])
        if p_aliases:
            default_attendance_name = p_aliases[0]

    return render_template(
        "settings.html",
        user=user,
        players=players,
        authored_bubbles=authored_bubbles,
        linked_player_positions=linked_player_positions,
        linked_player_primary=linked_player_primary,
        default_attendance_name=default_attendance_name,
    )


@auth_bp.route("/settings/profile", methods=["POST"])
@require_tier(Tier.USER)
def update_profile():
    """Update profile attendance name, player connection request, and avatar picture."""
    user = get_current_user()
    attendance_name = request.form.get("attendance_name", "").strip()
    player_id_provided = "player_id" in request.form
    player_id_raw = request.form.get("player_id", "")
    player_id = int(player_id_raw) if player_id_raw.isdigit() and int(player_id_raw) > 0 else None

    avatar_file = user.get("avatar_file")
    avatar_upload = request.files.get("avatar")

    if avatar_upload and avatar_upload.filename:
        ext = avatar_upload.filename.rsplit(".", 1)[-1].lower() if "." in avatar_upload.filename else ""
        if ext in ("png", "jpg", "jpeg", "webp", "gif"):
            upload_dir = Path(__file__).resolve().parents[2] / "web" / "static" / "uploads" / "avatars"
            upload_dir.mkdir(parents=True, exist_ok=True)
            filename = f"user_{user['id']}_{int(time.time())}.{ext}"
            filepath = upload_dir / filename
            avatar_upload.save(str(filepath))
            avatar_file = f"uploads/avatars/{filename}"
        else:
            flash("Invalid image format. Supported formats: PNG, JPG, WEBP, GIF.", "warning")

    glicko_opt_out = 1 if request.form.get("glicko_opt_out") else 0
    stats_opt_out = 1 if request.form.get("stats_opt_out") else 0

    conn = get_accounts_connection()
    try:
        old_opt_out = int(user.get("glicko_opt_out") or 0)
        old_stats_opt_out = int(user.get("stats_opt_out") or 0)
        old_eff_name = get_effective_attendance_name(user)
        current_linked_id = user.get("player_id")

        update_user_profile(
            conn,
            user["id"],
            attendance_name=attendance_name if attendance_name else "",
            avatar_file=avatar_file,
            glicko_opt_out=glicko_opt_out,
            stats_opt_out=stats_opt_out,
        )

        if glicko_opt_out != old_opt_out or stats_opt_out != old_stats_opt_out:
            invalidate_stats_cache()

        if glicko_opt_out != old_opt_out:
            record_webmaster_notification(
                conn,
                "opt_out_changed",
                user["id"],
                user["username"],
                f"Glicko-Opt-Out {'aktiviert' if glicko_opt_out else 'deaktiviert'}",
            )

        if stats_opt_out != old_stats_opt_out:
            record_webmaster_notification(
                conn,
                "opt_out_changed",
                user["id"],
                user["username"],
                f"Stat-Opt-Out {'aktiviert' if stats_opt_out else 'deaktiviert'}",
            )

        # Handle player profile connection logic
        if player_id_provided and player_id != current_linked_id:
            if user.get("role") == "webmaster":
                link_user_to_player(conn, user["id"], player_id)
                record_webmaster_notification(
                    conn,
                    "player_link_changed",
                    user["id"],
                    user["username"],
                    f"Spieler #{player_id} zugewiesen" if player_id else "Spieler-Verknüpfung getrennt",
                )
                flash("Profile settings and player connection updated!", "success")
            else:
                request_player_link(conn, user["id"], player_id)
                record_webmaster_notification(
                    conn,
                    "player_link_requested",
                    user["id"],
                    user["username"],
                    f"Spieler-Verknüpfung #{player_id} angefragt" if player_id else "Spieler-Verknüpfung getrennt",
                )
                if player_id:
                    flash("Profile saved! Your player connection request has been sent for Webmaster approval.", "info")
                else:
                    flash("Player profile disconnected.", "info")
        else:
            flash("Profile settings updated successfully!", "success")

        # Sync effective attendance name with planner attendee records
        updated_user = get_user_by_id(conn, user["id"])
        new_eff_name = get_effective_attendance_name(updated_user)

        if new_eff_name != old_eff_name:
            record_webmaster_notification(
                conn,
                "profile_updated",
                user["id"],
                user["username"],
                f"Planer-Name geändert: '{new_eff_name}'",
            )

        if new_eff_name:
            p_conn = get_planner_connection()
            try:
                update_user_attendee_names(p_conn, user["id"], new_eff_name)
            finally:
                p_conn.close()
    finally:
        conn.close()

    # Update player position preferences if user has a confirmed linked player
    effective_player_id = (player_id if (user.get("role") == "webmaster" and player_id_provided) else None) or user.get("player_id")
    if effective_player_id and ("positions" in request.form or "primary_position" in request.form or request.form.get("positions_submitted") == "1"):
        pos_list = request.form.getlist("positions")
        valid_positions = {"GK", "DEF", "MID", "ATT"}
        clean_positions = [p.upper() for p in pos_list if p.upper() in valid_positions]
        raw_primary = request.form.get("primary_position", "").strip().upper()
        primary_pos = raw_primary if raw_primary in clean_positions else None

        main_conn = get_main_connection()
        try:
            set_player_positions(main_conn, effective_player_id, clean_positions, primary_pos)
        finally:
            main_conn.close()
        invalidate_stats_cache()

    return redirect(url_for("auth.settings"))


@auth_bp.route("/settings/password", methods=["POST"])
@require_tier(Tier.USER)
def update_password():
    """Change account password."""
    user = get_current_user()
    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")

    if not check_password_hash(user["password_hash"], current_password):
        flash("Current password is incorrect.", "danger")
        return redirect(url_for("auth.settings"))

    if len(new_password) < 8:
        flash("New password must be at least 8 characters long.", "warning")
        return redirect(url_for("auth.settings"))

    if new_password != confirm_password:
        flash("New passwords do not match.", "warning")
        return redirect(url_for("auth.settings"))

    conn = get_accounts_connection()
    try:
        update_user_password(conn, user["id"], generate_password_hash(new_password))
        flash("Your password has been changed successfully.", "success")
    finally:
        conn.close()

    return redirect(url_for("auth.settings"))


@auth_bp.route("/admin/users/<int:user_id>/delete", methods=["POST"])
@require_webmaster
def delete_user_route(user_id):
    """Permanently delete a user account with 2-step verification and automatic database backup."""
    curr_user = get_current_user()
    if curr_user and curr_user["id"] == user_id:
        flash("You cannot delete your own active Webmaster account.", "danger")
        return redirect(url_for("auth.admin_users"))

    conn = get_accounts_connection()
    try:
        target_user = get_user_by_id(conn, user_id)
        if not target_user:
            flash("User account not found.", "warning")
            return redirect(url_for("auth.admin_users"))

        confirm_1 = request.form.get("confirm_1") == "yes"
        confirm_username = request.form.get("confirm_username", "").strip()

        if not (confirm_1 and confirm_username.lower() == target_user["username"].lower()):
            flash("Two-step verification failed. Username confirmation did not match.", "warning")
            return redirect(url_for("auth.admin_users"))

        wiped_user, backup_name = backup_and_delete_user(conn, user_id)
        flash(f"Account '{wiped_user['username']}' (#{wiped_user['id']}) was wiped. Backup archived to data/backups/accounts/{backup_name}.", "success")
    finally:
        conn.close()

    return redirect(url_for("auth.admin_users"))


@auth_bp.route("/set-language/<lang>", methods=["GET", "POST"])
def set_language(lang):
    """Switch active interface language (de or en)."""
    if lang in ("de", "en"):
        session["lang"] = lang
    next_url = request.args.get("next") or request.referrer or url_for("stats.home")
    if next_url.startswith("//") or (not next_url.startswith("/") and not next_url.startswith(request.host_url)):
        next_url = url_for("stats.home")
    return redirect(next_url)


# =========================================================================
# Feedback System Routes
# =========================================================================

@auth_bp.route("/api/feedback", methods=["POST"])
def submit_feedback():
    """Submit user/visitor feedback with categorized diagnostics."""
    data = request.get_json(silent=True) or request.form
    category = (data.get("category") or "general").strip()
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"success": False, "error": "Bitte gib eine Beschreibung ein."}), 400
    if category not in ("mobile_handling", "general"):
        category = "general"

    user = get_current_user()
    user_id = user["id"] if user else None
    username = (user["username"] if user else (data.get("username") or "Gast")).strip()
    page_url = (data.get("page_url") or "").strip()
    viewport = (data.get("viewport") or "").strip()
    screen_res = (data.get("screen_res") or "").strip()
    touch_support = 1 if data.get("touch_support") in (1, True, "1", "true") else 0
    user_agent = (data.get("user_agent") or request.headers.get("User-Agent") or "").strip()

    conn = get_accounts_connection()
    try:
        feedback_id = create_feedback_entry(
            conn,
            category=category,
            message=message,
            user_id=user_id,
            username=username,
            page_url=page_url,
            viewport=viewport,
            screen_res=screen_res,
            touch_support=touch_support,
            user_agent=user_agent,
        )
        cat_label = "Mobile Handling" if category == "mobile_handling" else "Allgemein"
        page_info = f" ({page_url})" if page_url else ""
        preview = message[:100] + ("..." if len(message) > 100 else "")
        record_webmaster_notification(
            conn,
            "feedback_submitted",
            user_id,
            username or "Gast",
            f"[{cat_label}]{page_info}: {preview}",
        )
    finally:
        conn.close()

    return jsonify({
        "success": True,
        "feedback_id": feedback_id,
        "message": "Feedback erfolgreich übermittelt. Vielen Dank!"
    })


@auth_bp.route("/admin/feedback", methods=["GET"])
@require_tier(Tier.ADMIN)
def admin_feedback():
    """Admin & Webmaster dashboard to review and manage user feedback."""
    category = request.args.get("category", "all")
    status = request.args.get("status", "all")
    conn = get_accounts_connection()
    try:
        entries = get_all_feedback(conn, category=category, status=status)
        counts = get_feedback_counts(conn)
    finally:
        conn.close()

    return render_template(
        "admin_feedback.html",
        entries=entries,
        counts=counts,
        active_category=category,
        active_status=status,
    )


@auth_bp.route("/admin/feedback/<int:feedback_id>/status", methods=["POST"])
@require_tier(Tier.ADMIN)
def admin_feedback_status(feedback_id):
    """Toggle or update status of a feedback entry ('open', 'resolved', 'archived')."""
    data = request.get_json(silent=True) or request.form
    new_status = data.get("status", "resolved")
    if new_status not in ("open", "resolved", "archived"):
        new_status = "resolved"

    conn = get_accounts_connection()
    try:
        success = update_feedback_status(conn, feedback_id, new_status)
    finally:
        conn.close()

    if request.is_json:
        return jsonify({"success": success})
    flash("Feedback-Status aktualisiert.", "success")
    return redirect(url_for("auth.admin_feedback"))


@auth_bp.route("/admin/feedback/<int:feedback_id>/delete", methods=["POST"])
@require_tier(Tier.ADMIN)
def admin_feedback_delete(feedback_id):
    """Delete a feedback entry."""
    conn = get_accounts_connection()
    try:
        success = delete_feedback_entry(conn, feedback_id)
    finally:
        conn.close()

    if request.is_json:
        return jsonify({"success": success})
    flash("Feedback-Eintrag gelöscht.", "success")
    return redirect(url_for("auth.admin_feedback"))


