import os
from pathlib import Path
import sqlite3

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def get_database_file():
    override = os.environ.get("RB48_DATABASE_FILE")
    return Path(override) if override else PROJECT_ROOT / "data" / "rb48.db"


DATABASE_FILE = get_database_file()


_migrated_db_paths = set()


def ensure_aliases_schema(connection):
    """Ensure the aliases table has the is_primary column and at least one primary alias per player."""
    db_file = str(get_database_file())
    if db_file in _migrated_db_paths:
        return
    try:
        cursor = connection.execute("PRAGMA table_info(aliases)")
        columns = [row[1] for row in cursor.fetchall()]
        if columns:
            if "is_primary" not in columns:
                connection.execute("ALTER TABLE aliases ADD COLUMN is_primary INTEGER NOT NULL DEFAULT 0")
                connection.commit()
            # Ensure every player has a primary alias
            connection.execute("""
                WITH ranked AS (
                    SELECT alias, player_id,
                           ROW_NUMBER() OVER (PARTITION BY player_id ORDER BY is_primary DESC, rowid ASC) as rn
                    FROM aliases
                )
                UPDATE aliases
                SET is_primary = CASE WHEN alias IN (SELECT alias FROM ranked WHERE rn = 1) THEN 1 ELSE 0 END
            """)
            connection.commit()
            _migrated_db_paths.add(db_file)
    except Exception:
        pass


def ensure_matches_schema(connection):
    """Ensure the matches table has the is_tournament column."""
    try:
        cursor = connection.execute("PRAGMA table_info(matches)")
        columns = [row[1] for row in cursor.fetchall()]
        if columns and "is_tournament" not in columns:
            connection.execute("ALTER TABLE matches ADD COLUMN is_tournament INTEGER NOT NULL DEFAULT 0")
            connection.commit()
    except Exception:
        pass


def get_connection():
    """Return a connection to the primary RB48 database with foreign keys enabled."""
    connection = sqlite3.connect(get_database_file())
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    ensure_aliases_schema(connection)
    ensure_matches_schema(connection)
    return connection


def create_players_table(connection):
    """Table of unique player identifiers."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS players (
            player_id INTEGER PRIMARY KEY
        )
    """)
    connection.commit()


def create_aliases_table(connection):
    """Table to store aliases for players."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS aliases (
            alias TEXT PRIMARY KEY,
            player_id INTEGER NOT NULL,
            is_primary INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (player_id) REFERENCES players(player_id)
        )
    """)
    connection.commit()
    ensure_aliases_schema(connection)


def create_positions_table(connection):
    """Table to store player positions with an optional primary flag."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS positions (
            player_id INTEGER NOT NULL,
            position TEXT NOT NULL,
            is_primary INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (player_id, position),
            FOREIGN KEY (player_id) REFERENCES players(player_id)
        )
    """)
    # Normalize any legacy positions with asterisks
    legacy_starred = connection.execute(
        "SELECT player_id, position, is_primary FROM positions WHERE position LIKE '%*%'"
    ).fetchall()
    if legacy_starred:
        for row in legacy_starred:
            clean_p = row["position"].replace("*", "").strip().upper()
            connection.execute(
                "DELETE FROM positions WHERE player_id = ? AND position = ?",
                (row["player_id"], row["position"])
            )
            connection.execute(
                "INSERT OR REPLACE INTO positions (player_id, position, is_primary) VALUES (?, ?, ?)",
                (row["player_id"], clean_p, 1)
            )
    connection.commit()


def create_ignored_aliases_table(connection):
    """Table to store aliases that should be ignored during match processing."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS ignored_aliases (
            alias TEXT NOT NULL PRIMARY KEY
        )
    """)
    connection.commit()


def create_matches_table(connection):
    """Table to store match headers and results."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS matches (
            match_id TEXT NOT NULL PRIMARY KEY,
            date TEXT NOT NULL,
            pitch TEXT NOT NULL,
            players_a INTEGER NOT NULL,
            players_b INTEGER NOT NULL,
            goals_a INTEGER NOT NULL,
            goals_b INTEGER NOT NULL,
            is_tournament INTEGER NOT NULL DEFAULT 0
        )
    """)
    connection.commit()


def create_match_players_table(connection):
    """Table to link players to matches they played in."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS match_players (
            match_id TEXT NOT NULL,
            player_id INTEGER NOT NULL,
            team TEXT NOT NULL,
            PRIMARY KEY (match_id, player_id),
            FOREIGN KEY (match_id) REFERENCES matches(match_id),
            FOREIGN KEY (player_id) REFERENCES players(player_id)
        )
    """)
    connection.commit()


def create_calibrations_table(connection):
    """Table to store custom initial rating calibrations for new players."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS calibrations (
            player_id INTEGER NOT NULL PRIMARY KEY,
            rating REAL NOT NULL,
            rd REAL NOT NULL,
            sigma REAL NOT NULL,
            FOREIGN KEY (player_id) REFERENCES players(player_id)
        )
    """)
    connection.commit()


def create_match_ratings_table(connection):
    """Historical rating snapshot for all players at the time of each match."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS match_ratings (
            match_id TEXT NOT NULL,
            player_id INTEGER NOT NULL,
            rating_type TEXT NOT NULL,
            rating REAL NOT NULL,
            rd REAL NOT NULL,
            sigma REAL NOT NULL,
            PRIMARY KEY (match_id, player_id, rating_type),
            FOREIGN KEY (match_id) REFERENCES matches(match_id),
            FOREIGN KEY (player_id) REFERENCES players(player_id)
        )
    """)
    connection.commit()


def create_ratings_table(connection):
    """Current Glicko ratings for all players across rating types."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS ratings (
            player_id INTEGER NOT NULL,
            rating_type TEXT NOT NULL,
            rating REAL NOT NULL,
            rd REAL NOT NULL,
            sigma REAL NOT NULL,
            PRIMARY KEY (player_id, rating_type),
            FOREIGN KEY (player_id) REFERENCES players(player_id)
        )
    """)
    connection.commit()


def create_player_calibrated_priors_table(connection):
    """Table to store discovered or calibrated priors for players at threshold graduation."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS player_calibrated_priors (
            player_id INTEGER NOT NULL,
            rating_type TEXT NOT NULL,
            rating REAL NOT NULL,
            rd REAL NOT NULL,
            sigma REAL NOT NULL,
            threshold INTEGER NOT NULL,
            is_auto INTEGER NOT NULL DEFAULT 1,
            calibrated_at TEXT NOT NULL,
            PRIMARY KEY (player_id, rating_type),
            FOREIGN KEY (player_id) REFERENCES players(player_id)
        )
    """)
    connection.commit()


def create_player_discovery_ratings_table(connection):
    """Table to store true discovery trajectory ratings for provisional matches (matches <= threshold)."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS player_discovery_ratings (
            player_id INTEGER NOT NULL,
            match_id TEXT NOT NULL,
            rating_type TEXT NOT NULL,
            rating REAL NOT NULL,
            rd REAL NOT NULL,
            sigma REAL NOT NULL,
            PRIMARY KEY (player_id, match_id, rating_type),
            FOREIGN KEY (player_id) REFERENCES players(player_id),
            FOREIGN KEY (match_id) REFERENCES matches(match_id)
        )
    """)
    connection.commit()


def main():
    DATABASE_FILE.parent.mkdir(parents=True, exist_ok=True)
    connection = get_connection()
    try:
        create_players_table(connection)
        create_aliases_table(connection)
        create_positions_table(connection)
        create_ignored_aliases_table(connection)
        create_matches_table(connection)
        create_match_players_table(connection)
        create_calibrations_table(connection)
        create_player_calibrated_priors_table(connection)
        create_player_discovery_ratings_table(connection)
        create_match_ratings_table(connection)
        create_ratings_table(connection)
        print(f"Database created at: {DATABASE_FILE}")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
