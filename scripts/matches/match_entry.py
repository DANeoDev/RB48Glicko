import csv
from datetime import datetime
from scripts.utils.timezone import get_cologne_file_timestamp, get_cologne_timestamp_str
import io
import os
from pathlib import Path
import re
import shutil

from scripts.database.db_matches import create_match, add_match_player, get_matches, get_match_teams, match_exists
from scripts.database.db_ratings import get_ratings, get_processed_match_ids, get_calibrations, set_calibration
from scripts.database.db_players import get_alias_lookup, get_ignored_aliases, add_ignored_alias, get_next_player_id, create_player, add_alias, add_position
from scripts.glicko.glicko2 import Glicko2, DEFAULT_RATING, DEFAULT_RD, DEFAULT_SIGMA
from scripts.glicko.glicko2_calculator import (
    glicko_table_to_ratings,
    ratings_to_glicko_table,
    update_match,
    write_match_ratings,
    write_glicko,
    initialize_player_ratings,
    clear_ratings,
    prepare_glicko_table,
    calculate_glicko,
    recalculate_glicko2_ratings,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MATCHES_DIR = PROJECT_ROOT / "matches"


def get_matches_dir():
    override = os.environ.get("RB48_MATCHES_DIR")
    p = Path(override) if override else PROJECT_ROOT / "matches"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_match_backup_dir():
    override = os.environ.get("RB48_MATCH_BACKUP_DIR")
    p = Path(override) if override else PROJECT_ROOT / "data" / "backups" / "matches"
    p.mkdir(parents=True, exist_ok=True)
    return p
CALIBRATION_LEVELS = {
    "extremely_weak": (0.15, "Extremely weak"),
    "weak": (0.35, "Weak"),
    "average": (None, "Average (standard)"),
    "strong": (0.65, "Strong"),
    "extremely_strong": (0.85, "Extremely strong"),
}

CERTAINTY_LEVELS = {
    "uncertain": (DEFAULT_RD, "Uncertain (standard — 350 RD)"),
    "somewhat_uncertain": (250.0, "Somewhat uncertain (250 RD)"),
    "moderate": (180.0, "Moderately certain (180 RD)"),
    "high": (120.0, "Very certain (120 RD)"),
    "extremely_certain": (80.0, "Extremely certain (80 RD)"),
}


def ensure_external_player_aliases(connection, count=1):
    """Ensure standard external player aliases exist in the ignored_aliases table."""
    existing = {a.casefold() for a in get_ignored_aliases(connection)}
    for i in range(1, count + 1):
        alias = f"Externer Spieler {i}"
        if alias.casefold() not in existing:
            add_ignored_alias(connection, alias)
            existing.add(alias.casefold())
    connection.commit()


def _percentile(values, percentile):
    if not values:
        return DEFAULT_RATING
    values = sorted(values)
    if len(values) == 1:
        return values[0]
    position = (len(values) - 1) * percentile
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    fraction = position - lower
    return values[lower] + (values[upper] - values[lower]) * fraction


def calibration_values(connection, level="average", certainty="uncertain"):
    if level not in CALIBRATION_LEVELS:
        raise ValueError("Invalid calibration level.")
    if certainty not in CERTAINTY_LEVELS:
        raise ValueError("Invalid certainty level.")

    rd = CERTAINTY_LEVELS[certainty][0]
    percentile, _ = CALIBRATION_LEVELS[level]
    if percentile is None:
        return {"rating": DEFAULT_RATING, "rd": rd, "sigma": DEFAULT_SIGMA}
    ratings = get_ratings(connection)
    total_ratings = [data["total"]["rating"] for data in ratings.values() if "total" in data]
    return {"rating": _percentile(total_ratings, percentile), "rd": rd, "sigma": DEFAULT_SIGMA}


def create_new_player(
    connection,
    alias,
    positions=None,
    calibration_level="average",
    main_position=None,
    certainty_level="uncertain",
):
    alias = alias.strip()
    if not alias:
        raise ValueError("Player name cannot be empty.")
    if alias in get_alias_lookup(connection):
        raise ValueError(f"The alias '{alias}' already exists.")
    player_id = get_next_player_id(connection)
    create_player(connection, player_id)
    add_alias(connection, alias, player_id)

    main_pos_clean = main_position.replace("*", "").strip().upper() if main_position else None
    all_positions = list(positions or [])
    if main_pos_clean and main_pos_clean in {"GK", "DEF", "MID", "ATT"} and main_pos_clean not in [p.replace("*", "").strip().upper() for p in all_positions]:
        all_positions.append(main_pos_clean)

    for position in all_positions:
        pos_clean = position.replace("*", "").strip().upper()
        if pos_clean in {"GK", "DEF", "MID", "ATT"}:
            is_pri = bool(main_pos_clean and pos_clean == main_pos_clean)
            add_position(connection, player_id, pos_clean, is_primary=is_pri)

    values = calibration_values(connection, calibration_level, certainty_level)
    set_calibration(connection, player_id, values["rating"], values["rd"], values["sigma"])
    connection.commit()
    return player_id, values


def next_match_id(connection, match_date):
    rows = connection.execute("SELECT match_id FROM matches WHERE date = ?", (match_date,)).fetchall()
    highest = 0
    for row in rows:
        match = re.fullmatch(rf"{re.escape(match_date)}-(\d+)", row["match_id"])
        if match:
            highest = max(highest, int(match.group(1)))
    return f"{match_date}-{highest + 1}"


def _write_match_file(connection, match_id, match_date, pitch, team_a_ids, team_b_ids, goals_a, goals_b, players_a_count=None, players_b_count=None):
    """Write the match to the matches folder. This folder is the match source of truth."""
    aliases = {row["player_id"]: row["alias"] for row in connection.execute("SELECT alias, player_id FROM aliases")}
    matches_dir = get_matches_dir()
    csv_file = matches_dir / f"{match_date}.csv"
    existing_ids = set()
    if csv_file.exists():
        with csv_file.open("r", encoding="utf-8-sig", newline="") as file:
            existing_ids = {row[0].strip() for row in csv.reader(file) if row and row[0].strip()}
    if match_id in existing_ids:
        return
    write_header = not csv_file.exists() or csv_file.stat().st_size == 0

    ext_a = (players_a_count - len(team_a_ids)) if (players_a_count and players_a_count > len(team_a_ids)) else 0
    ext_b = (players_b_count - len(team_b_ids)) if (players_b_count and players_b_count > len(team_b_ids)) else 0

    team_a_names = [aliases[p] for p in team_a_ids] + [f"Externer Spieler {i+1}" for i in range(ext_a)]
    team_b_names = [aliases[p] for p in team_b_ids] + [f"Externer Spieler {ext_a + i + 1}" for i in range(ext_b)]

    with csv_file.open("a", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        if write_header:
            writer.writerow(["match_id", "pitch", "team A", "team B", "goals A", "goals B"])
        writer.writerow([
            match_id,
            pitch,
            ",".join(team_a_names),
            ",".join(team_b_names),
            goals_a,
            goals_b,
        ])


def add_match(connection, match_date, pitch, team_a_ids, team_b_ids, goals_a, goals_b, players_a_count=None, players_b_count=None, match_id=None, is_tournament=False):
    """Persist a match through the canonical pipeline: matches file first, then SQLite."""
    match_id = match_id or next_match_id(connection, match_date)
    if match_exists(connection, match_id):
        raise ValueError(f"Match {match_id} already exists.")
    players_a_count = len(team_a_ids) if players_a_count is None else players_a_count
    players_b_count = len(team_b_ids) if players_b_count is None else players_b_count

    ext_a = players_a_count - len(team_a_ids)
    ext_b = players_b_count - len(team_b_ids)
    if ext_a > 0 or ext_b > 0:
        ensure_external_player_aliases(connection, ext_a + ext_b)

    _write_match_file(connection, match_id, match_date, pitch, team_a_ids, team_b_ids, goals_a, goals_b, players_a_count, players_b_count)

    connection.execute("BEGIN")
    try:
        create_match(connection, match_id, match_date, pitch, players_a_count, players_b_count, goals_a, goals_b, is_tournament=is_tournament)
        for player_id in team_a_ids:
            add_match_player(connection, match_id, player_id, "a")
        for player_id in team_b_ids:
            add_match_player(connection, match_id, player_id, "b")
        connection.commit()
    except Exception:
        connection.rollback()
        raise

    try:
        from scripts.accounts.database import shift_match_history_noise_bubbles
        shift_match_history_noise_bubbles(shift_slots=1)
    except Exception:
        pass

    return match_id


def process_new_matches(connection):
    matches = get_matches(connection)
    processed_ids = get_processed_match_ids(connection)
    new_matches = sorted([m for m in matches.values() if m["match_id"] not in processed_ids], key=lambda m: m["match_id"])
    if not new_matches:
        return 0
    calibrations = get_calibrations(connection)
    clear_ratings(connection)
    prepared_glicko = prepare_glicko_table(connection, matches, calibrations)
    glickos = calculate_glicko(connection, matches, prepared_glicko)
    write_glicko(connection, glickos)
    return len(new_matches)


def parse_uploaded_matches(file_bytes):
    reader = csv.reader(io.StringIO(file_bytes.decode("utf-8-sig")))
    rows = []
    for line_number, row in enumerate(reader, start=1):
        if not row or all(not cell.strip() for cell in row):
            continue
        if len(row) < 6:
            raise ValueError(f"Line {line_number}: expected 6 columns (match_id, pitch, team A, team B, goals A, goals B).")
        rows.append(row[:6])
    return rows


def resolve_uploaded_match(row, alias_lookup, ignored_aliases):
    match_id, pitch, team_a_text, team_b_text, goals_a, goals_b = row
    match_date = match_id.rsplit("-", 1)[0]
    if pitch not in ("box", "hf"):
        raise ValueError(f"{match_id}: pitch must be 'box' or 'hf'.")
    try:
        goals_a, goals_b = int(goals_a), int(goals_b)
    except ValueError:
        raise ValueError(f"{match_id}: goals must be integers.")

    def resolve_team(text):
        ids = []
        for alias in (name.strip() for name in text.split(",")):
            if not alias:
                continue
            if alias in alias_lookup:
                ids.append(alias_lookup[alias])
            elif alias in ignored_aliases:
                continue
            else:
                raise ValueError(f"{match_id}: unknown player alias '{alias}'.")
        return ids

    team_a, team_b = resolve_team(team_a_text), resolve_team(team_b_text)
    if set(team_a) & set(team_b):
        raise ValueError(f"{match_id}: a player appears on both teams.")
    if len(team_a) != len(set(team_a)) or len(team_b) != len(set(team_b)):
        raise ValueError(f"{match_id}: a player appears more than once.")
    return {
        "match_id": match_id,
        "date": match_date,
        "pitch": pitch,
        "team_a": team_a,
        "team_b": team_b,
        "goals_a": goals_a,
        "goals_b": goals_b,
        "players_a": len(team_a_text.split(",")) if team_a_text.strip() else 0,
        "players_b": len(team_b_text.split(",")) if team_b_text.strip() else 0,
    }


def import_uploaded_matches(connection, file_bytes):
    rows = parse_uploaded_matches(file_bytes)
    alias_lookup = get_alias_lookup(connection)
    ignored_aliases = get_ignored_aliases(connection)
    imported = []
    for row in rows:
        parsed = resolve_uploaded_match(row, alias_lookup, ignored_aliases)
        if match_exists(connection, parsed["match_id"]):
            continue
        add_match(
            connection,
            parsed["date"],
            parsed["pitch"],
            parsed["team_a"],
            parsed["team_b"],
            parsed["goals_a"],
            parsed["goals_b"],
            parsed["players_a"],
            parsed["players_b"],
            parsed["match_id"],
        )
        imported.append(parsed["match_id"])
    return imported, process_new_matches(connection) if imported else 0


def delete_match(connection, match_id):
    """
    Delete a match from SQLite and the matches CSV file, then recalculate all Glicko ratings.
    Creates an archival snapshot of the matchday CSV in data/backups/matches/ before modifying it,
    and logs the deleted match to data/backups/matches/deleted_matches.csv.
    Returns a dict with deletion metadata.
    """
    row = connection.execute("SELECT date FROM matches WHERE match_id = ?", (match_id,)).fetchone()
    if not row:
        raise ValueError(f"Match '{match_id}' not found.")
    match_date = row["date"]

    # 1. Archive the matchday CSV file before modifying or deleting it
    matches_dir = get_matches_dir()
    backup_dir = get_match_backup_dir()
    csv_file = matches_dir / f"{match_date}.csv"
    backup_filename = None
    deleted_rows_info = []

    if csv_file.exists():
        with csv_file.open("r", encoding="utf-8-sig", newline="") as f:
            reader = list(csv.reader(f))
        if reader:
            header = reader[0]
            remaining_rows = []
            for r in reader[1:]:
                if not r or not any(cell.strip() for cell in r):
                    continue
                if r[0].strip() == match_id:
                    deleted_rows_info.append(r)
                else:
                    remaining_rows.append(r)

            # Create timestamped snapshot of the matchday CSV
            timestamp = get_cologne_file_timestamp()
            backup_filename = f"{match_date}_{timestamp}_before_{match_id}.csv"
            backup_path = backup_dir / backup_filename
            shutil.copy2(csv_file, backup_path)

            # Write deleted match details to the audit log
            audit_log = backup_dir / "deleted_matches.csv"
            write_audit_header = not audit_log.exists() or audit_log.stat().st_size == 0
            with audit_log.open("a", encoding="utf-8", newline="") as af:
                awriter = csv.writer(af)
                if write_audit_header:
                    awriter.writerow([
                        "deleted_at",
                        "match_id",
                        "match_date",
                        "pitch",
                        "team_a",
                        "team_b",
                        "goals_a",
                        "goals_b",
                        "backup_file",
                    ])
                for drow in deleted_rows_info:
                    pitch = drow[1] if len(drow) > 1 else ""
                    team_a = drow[2] if len(drow) > 2 else ""
                    team_b = drow[3] if len(drow) > 3 else ""
                    goals_a = drow[4] if len(drow) > 4 else ""
                    goals_b = drow[5] if len(drow) > 5 else ""
                    awriter.writerow([
                        get_cologne_timestamp_str(),
                        match_id,
                        match_date,
                        pitch,
                        team_a,
                        team_b,
                        goals_a,
                        goals_b,
                        backup_filename,
                    ])

            # Update or unlink original CSV file
            if not remaining_rows:
                try:
                    csv_file.unlink()
                except OSError:
                    pass
            else:
                with csv_file.open("w", encoding="utf-8", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(header)
                    writer.writerows(remaining_rows)

    # 2. Delete from SQLite (child tables first to satisfy foreign key constraints)
    has_discovery_table = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='player_discovery_ratings'"
    ).fetchone() is not None

    connection.execute("BEGIN")
    try:
        if has_discovery_table:
            connection.execute("DELETE FROM player_discovery_ratings WHERE match_id = ?", (match_id,))
        connection.execute("DELETE FROM match_ratings WHERE match_id = ?", (match_id,))
        connection.execute("DELETE FROM match_players WHERE match_id = ?", (match_id,))
        connection.execute("DELETE FROM matches WHERE match_id = ?", (match_id,))
        connection.commit()
    except Exception:
        connection.rollback()
        raise

    # 3. Recalculate Glicko ratings from scratch across all remaining matches
    recalculate_glicko2_ratings(connection=connection, create_backup=False)

    try:
        from scripts.accounts.database import shift_match_history_noise_bubbles
        shift_match_history_noise_bubbles(shift_slots=-1)
    except Exception:
        pass

    return {
        "success": True,
        "match_id": match_id,
        "backup_file": backup_filename,
    }


def update_match_pitch(connection, match_id, new_pitch):
    """
    Update a match's pitch type ('box' or 'hf') in both SQLite and its matchday CSV file,
    creating a CSV backup first, then recalculate all Glicko-2 rating tracks.
    Returns a dict with update metadata.
    """
    new_pitch = (new_pitch or "").strip().lower()
    if new_pitch not in ("box", "hf"):
        raise ValueError(f"Invalid pitch type '{new_pitch}'. Must be 'box' or 'hf'.")

    row = connection.execute(
        "SELECT date, pitch FROM matches WHERE match_id = ?",
        (match_id,),
    ).fetchone()
    if not row:
        raise ValueError(f"Match '{match_id}' not found.")

    match_date = row["date"]
    old_pitch = (row["pitch"] or "").strip().lower()
    if old_pitch == new_pitch:
        return {
            "success": True,
            "match_id": match_id,
            "old_pitch": old_pitch,
            "new_pitch": new_pitch,
            "changed": False,
            "backup_file": None,
        }

    # 1. Update the matchday CSV file (source of truth) with backup
    matches_dir = get_matches_dir()
    backup_dir = get_match_backup_dir()
    csv_file = matches_dir / f"{match_date}.csv"
    backup_filename = None

    if csv_file.exists():
        with csv_file.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))

        timestamp = get_cologne_file_timestamp()
        backup_filename = f"{match_date}_{timestamp}_before_pitch_{match_id}.csv"
        backup_path = backup_dir / backup_filename
        shutil.copy2(csv_file, backup_path)

        for r in rows:
            if r and r[0].strip() == match_id and len(r) > 1:
                r[1] = new_pitch

        with csv_file.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerows(rows)

    # 2. Update pitch in SQLite
    connection.execute("BEGIN")
    try:
        connection.execute(
            "UPDATE matches SET pitch = ? WHERE match_id = ?",
            (new_pitch, match_id),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise

    # 3. Recalculate all Glicko-2 rating tracks from scratch
    recalculate_glicko2_ratings(connection=connection, create_backup=False)

    return {
        "success": True,
        "match_id": match_id,
        "old_pitch": old_pitch,
        "new_pitch": new_pitch,
        "changed": True,
        "backup_file": backup_filename,
    }
