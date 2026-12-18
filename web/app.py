import os
import sys
from datetime import timedelta
from pathlib import Path

PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask, session  # noqa: E402
from web.routes import register_routes  # noqa: E402
from web.services.translations import (  # noqa: E402
    format_date_localized,
    get_current_lang,
    t,
)
from web.services.security import (  # noqa: E402
    Tier,
    get_actual_tier,
    get_current_user,
    get_effective_tier,
    has_tier,
)
from scripts.utils.timezone import (  # noqa: E402
    COLOGNE_TZ,
    get_cologne_now,
    format_cologne_datetime,
)


def load_env_file():
    """Load key-value environment variables from .env if present."""
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if env_file.exists():
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    key = key.strip()
                    value = value.strip().strip("'\"")
                    if key and key not in os.environ:
                        os.environ[key] = value


def _resolve_secret_key() -> str | bytes:
    """Return RB48_SECRET_KEY or a persistent local key stored in data/.secret_key."""
    env_key = os.environ.get("RB48_SECRET_KEY")
    if env_key:
        return env_key
    key_file = Path(PROJECT_ROOT) / "data" / ".secret_key"
    try:
        if key_file.exists():
            stored = key_file.read_text(encoding="utf-8").strip()
            if stored:
                return stored
        key_file.parent.mkdir(parents=True, exist_ok=True)
        generated = os.urandom(32).hex()
        key_file.write_text(generated, encoding="utf-8")
        try:
            os.chmod(key_file, 0o600)
        except OSError:
            pass
        return generated
    except OSError:
        return os.urandom(32)


def create_app():
    load_env_file()
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=90)
    app.config["SESSION_REFRESH_EACH_REQUEST"] = True
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.secret_key = _resolve_secret_key()

    @app.context_processor
    def inject_template_context():
        user = get_current_user()
        lang = get_current_lang()

        unseen_achievements_count = 0
        if user and user.get("player_id"):
            try:
                from web.services.cache import get_cached_stats_data, get_stats_cache_version
                ach_token = f"{get_stats_cache_version()}:{user.get('player_id')}:{int(has_tier(Tier.GLICKO_USER))}:{get_cologne_now().strftime('%Y-%m-%d-%H')}"
                if "unseen_achievements_count" not in session or session.get("unseen_achievements_token") != ach_token:
                    from scripts.analysis.achievements import get_user_unseen_achievements_count
                    cached_stats = None
                    try:
                        cached_stats = get_cached_stats_data()
                    except Exception:
                        cached_stats = None
                    historical_snapshots = cached_stats.get("historical_snapshots") if cached_stats else None
                    unseen_achievements_count = get_user_unseen_achievements_count(
                        user["id"],
                        user["player_id"],
                        user_has_glicko_tier=has_tier(Tier.GLICKO_USER),
                        historical_snapshots=historical_snapshots,
                    )
                    session["unseen_achievements_count"] = unseen_achievements_count
                    session["unseen_achievements_token"] = ach_token
                else:
                    unseen_achievements_count = session.get("unseen_achievements_count", 0)
            except Exception:
                unseen_achievements_count = 0

        unseen_webmaster_notifications_count = 0
        if user and user.get("role") == "webmaster":
            try:
                from scripts.accounts.database import get_accounts_connection, get_unseen_webmaster_notifications_count
                acc_conn = get_accounts_connection()
                try:
                    unseen_webmaster_notifications_count = get_unseen_webmaster_notifications_count(acc_conn, user["id"])
                finally:
                    acc_conn.close()
            except Exception:
                unseen_webmaster_notifications_count = 0

        can_switch_model = False
        active_model = "glicko"

        return {
            "current_user": user,
            "effective_tier": get_effective_tier(),
            "actual_tier": get_actual_tier(user),
            "Tier": Tier,
            "has_tier": has_tier,
            "is_webmaster": has_tier(Tier.WEBMASTER),
            "is_admin": has_tier(Tier.ADMIN),
            "simulated_tier": session.get("simulated_tier") if user and user.get("role") == "webmaster" else None,
            "active_model": active_model,
            "can_switch_model": can_switch_model,
            "current_lang": lang,
            "t": t,
            "get_current_lang": get_current_lang,
            "format_date_localized": format_date_localized,
            "unseen_achievements_count": unseen_achievements_count,
            "unseen_webmaster_notifications_count": unseen_webmaster_notifications_count,
            "cologne_now": get_cologne_now,
            "format_cologne_datetime": format_cologne_datetime,
        }

    app.jinja_env.filters["cologne_datetime"] = format_cologne_datetime
    register_routes(app)
    return app


app = create_app()

if __name__ == "__main__":
    debug_mode = os.environ.get("FLASK_DEBUG", "0").lower() in ("1", "true", "yes")
    app.run(debug=debug_mode)
