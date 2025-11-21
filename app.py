import os
import csv
import io
from datetime import datetime, date, timedelta

from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func

# Load .env (for local / Codespaces use)
load_dotenv()

app = Flask(__name__)

# Get DB URL from env
db_url = os.environ.get("DATABASE_URL")

# Render / Neon sometimes give postgres://; SQLAlchemy wants postgresql://
if db_url and db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)

app.config["SQLALCHEMY_DATABASE_URI"] = db_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)


class GameResult(db.Model):
    __tablename__ = "game_results"

    id = db.Column(db.Integer, primary_key=True)
    game_name = db.Column(db.String(100), nullable=False)
    score = db.Column(db.Integer, nullable=False)
    time_seconds = db.Column(db.Integer, nullable=True)  # optional
    played_date = db.Column(db.Date, nullable=False, default=date.today)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    def formatted_time(self):
        """Return time_seconds as 'MM:SS' or 'HH:MM:SS', or '-' if None."""
        if self.time_seconds is None:
            return "-"
        total = self.time_seconds
        hours = total // 3600
        minutes = (total % 3600) // 60
        seconds = total % 60
        if hours:
            return f"{hours:d}:{minutes:02d}:{seconds:02d}"
        else:
            return f"{minutes:d}:{seconds:02d}"


def parse_time_to_seconds(time_str):
    """
    Accepts:
    - 'MM:SS'  -> minutes, seconds
    - 'HH:MM:SS' -> hours, minutes, seconds
    - empty / None -> returns None
    """
    if not time_str:
        return None

    parts = time_str.strip().split(":")
    try:
        parts = [int(p) for p in parts]
    except ValueError:
        return None

    if len(parts) == 2:
        m, s = parts
        return m * 60 + s
    elif len(parts) == 3:
        h, m, s = parts
        return h * 3600 + m * 60 + s
    else:
        return None


# ---------- WORDLE-SPECIFIC ANALYTICS HELPERS ----------

def compute_wordle_metrics(results):
    """
    results: list of GameResult objects (all with game_name == 'Wordle')
    Returns dict with:
      - total_plays
      - avg_score
      - avg_last_7
      - current_streak_days
      - best_streak_days
      - score_distribution: {score: count}
    """
    if not results:
        return {
            "total_plays": 0,
            "avg_score": None,
            "avg_last_7": None,
            "current_streak_days": 0,
            "best_streak_days": 0,
            "score_distribution": {},
        }

    # Sort by played_date then created_at ASC for chronological order
    ordered = sorted(results, key=lambda r: (r.played_date, r.created_at))

    scores = [r.score for r in ordered]
    total_plays = len(scores)
    avg_score = sum(scores) / total_plays if total_plays else None

    # Moving average last 7 plays
    last7 = scores[-7:]
    avg_last_7 = sum(last7) / len(last7) if last7 else None

    # Score distribution (e.g. guesses 1–6, 7+ as '7+')
    dist = {}
    for s in scores:
        key = s if 1 <= s <= 6 else "7+"
        dist[key] = dist.get(key, 0) + 1

    # Streaks: consider a "successful" Wordle = score between 1 and 6
    # Build set of successful dates
    success_dates = set()
    date_best_score = {}

    for r in ordered:
        # track best score per date
        d = r.played_date
        if d not in date_best_score or r.score < date_best_score[d]:
            date_best_score[d] = r.score

    for d, best_score in date_best_score.items():
        if 1 <= best_score <= 6:
            success_dates.add(d)

    if not success_dates:
        return {
            "total_plays": total_plays,
            "avg_score": avg_score,
            "avg_last_7": avg_last_7,
            "current_streak_days": 0,
            "best_streak_days": 0,
            "score_distribution": dist,
        }

    # Current streak: count backwards from most recent success date,
    # requiring consecutive calendar days.
    sorted_success_desc = sorted(success_dates, reverse=True)
    current_streak = 0
    prev = None
    for d in sorted_success_desc:
        if prev is None:
            current_streak = 1
            prev = d
        else:
            if prev - d == timedelta(days=1):
                current_streak += 1
                prev = d
            else:
                # gap breaks current streak
                break

    # Best streak: scan forward
    sorted_success_asc = sorted(success_dates)
    best_streak = 1
    streak = 1
    prev = sorted_success_asc[0]
    for d in sorted_success_asc[1:]:
        if d - prev == timedelta(days=1):
            streak += 1
            best_streak = max(best_streak, streak)
        else:
            streak = 1
        prev = d

    return {
        "total_plays": total_plays,
        "avg_score": avg_score,
        "avg_last_7": avg_last_7,
        "current_streak_days": current_streak,
        "best_streak_days": best_streak,
        "score_distribution": dist,
    }


# ---------- ROUTES ----------

@app.route("/", methods=["GET", "POST"])
def index():
    # Handle new single entry
    if request.method == "POST" and "game_name" in request.form:
        game_name = request.form.get("game_name", "").strip()
        score_raw = request.form.get("score", "").strip()
        time_raw = request.form.get("time", "").strip()
        date_raw = request.form.get("played_date", "").strip()

        if not game_name or not score_raw:
            return redirect(url_for("index"))

        try:
            score = int(score_raw)
        except ValueError:
            return redirect(url_for("index"))

        time_seconds = parse_time_to_seconds(time_raw)

        try:
            if date_raw:
                played_date = datetime.strptime(date_raw, "%Y-%m-%d").date()
            else:
                played_date = date.today()
        except ValueError:
            played_date = date.today()

        result = GameResult(
            game_name=game_name,
            score=score,
            time_seconds=time_seconds,
            played_date=played_date,
        )
        db.session.add(result)
        db.session.commit()

        # Preserve filter if one is selected
        current_game = request.args.get("game", "all")
        return redirect(url_for("index", game=current_game))

    # GET: filter + list
    selected_game = request.args.get("game", "all")

    query = GameResult.query
    if selected_game != "all":
        query = query.filter(GameResult.game_name == selected_game)

    results = query.order_by(
        GameResult.played_date.desc(),
        GameResult.created_at.desc()
    ).all()

    # Distinct game names for filter dropdown
    distinct_games = (
        db.session.query(GameResult.game_name)
        .distinct()
        .order_by(GameResult.game_name)
        .all()
    )
    # Flatten list of tuples -> list of strings
    game_names = [g[0] for g in distinct_games]

    return render_template(
        "index.html",
        results=results,
        game_names=game_names,
        selected_game=selected_game,
    )


@app.route("/import", methods=["POST"])
def import_csv():
    """
    Import CSV with columns:
    game_name, score, time, played_date

    - time is optional (MM:SS or HH:MM:SS)
    - played_date is optional (YYYY-MM-DD)
    """
    file = request.files.get("file")
    if not file or file.filename == "":
        return redirect(url_for("index"))

    try:
        data = file.read().decode("utf-8")
    except Exception:
        return redirect(url_for("index"))

    f = io.StringIO(data)
    reader = csv.DictReader(f)

    for row in reader:
        game_name = (row.get("game_name") or "").strip()
        score_raw = (row.get("score") or "").strip()
        time_raw = (row.get("time") or "").strip()
        date_raw = (row.get("played_date") or "").strip()

        if not game_name or not score_raw:
            continue

        try:
            score = int(score_raw)
        except ValueError:
            continue

        time_seconds = parse_time_to_seconds(time_raw)

        try:
            if date_raw:
                played_date = datetime.strptime(date_raw, "%Y-%m-%d").date()
            else:
                played_date = date.today()
        except ValueError:
            played_date = date.today()

        result = GameResult(
            game_name=game_name,
            score=score,
            time_seconds=time_seconds,
            played_date=played_date,
        )
        db.session.add(result)

    db.session.commit()

    # After import, back to index
    return redirect(url_for("index"))


@app.route("/stats")
def stats():
    # Per-game score stats
    score_stats = (
        db.session.query(
            GameResult.game_name.label("game_name"),
            func.count(GameResult.id).label("count"),
            func.avg(GameResult.score).label("avg_score"),
            func.min(GameResult.score).label("min_score"),
            func.max(GameResult.score).label("max_score"),
        )
        .group_by(GameResult.game_name)
        .order_by(GameResult.game_name)
        .all()
    )

    # Per-game time stats (only for rows with time_seconds)
    time_stats = (
        db.session.query(
            GameResult.game_name.label("game_name"),
            func.count(GameResult.id).label("count"),
            func.avg(GameResult.time_seconds).label("avg_time"),
            func.min(GameResult.time_seconds).label("min_time"),
            func.max(GameResult.time_seconds).label("max_time"),
        )
        .filter(GameResult.time_seconds.isnot(None))
        .group_by(GameResult.game_name)
        .order_by(GameResult.game_name)
        .all()
    )

    # Recent activity – last 30 days
    thirty_days_ago = date.today() - timedelta(days=30)
    recent_counts = (
        db.session.query(
            GameResult.played_date,
            func.count(GameResult.id).label("count"),
        )
        .filter(GameResult.played_date >= thirty_days_ago)
        .group_by(GameResult.played_date)
        .order_by(GameResult.played_date)
        .all()
    )

    # Data for charts
    score_labels = [row.game_name for row in score_stats]
    score_avgs = [float(row.avg_score or 0) for row in score_stats]

    recent_labels = [row.played_date.strftime("%Y-%m-%d") for row in recent_counts]
    recent_values = [row.count for row in recent_counts]

    return render_template(
        "stats.html",
        score_stats=score_stats,
        time_stats=time_stats,
        recent_counts=recent_counts,
        score_labels=score_labels,
        score_avgs=score_avgs,
        recent_labels=recent_labels,
        recent_values=recent_values,
    )


@app.route("/game/<game_name>")
def game_detail(game_name):
    # All results for a single game
    results = (
        GameResult.query
        .filter(GameResult.game_name == game_name)
        .order_by(GameResult.played_date.desc(), GameResult.created_at.desc())
        .all()
    )

    if not results:
        # Simple "no data" view (you can customize/404 if you like)
        return render_template(
            "game_detail.html",
            game_name=game_name,
            results=[],
            score_stats=None,
            time_stats=None,
            date_labels=[],
            score_values=[],
            wordle_metrics=None,
        )

    # Score stats for this game
    score_stats = (
        db.session.query(
            func.count(GameResult.id).label("count"),
            func.avg(GameResult.score).label("avg_score"),
            func.min(GameResult.score).label("min_score"),
            func.max(GameResult.score).label("max_score"),
        )
        .filter(GameResult.game_name == game_name)
        .one()
    )

    # Time stats for this game
    time_stats = (
        db.session.query(
            func.count(GameResult.id).label("count"),
            func.avg(GameResult.time_seconds).label("avg_time"),
            func.min(GameResult.time_seconds).label("min_time"),
            func.max(GameResult.time_seconds).label("max_time"),
        )
        .filter(
            GameResult.game_name == game_name,
            GameResult.time_seconds.isnot(None),
        )
        .one_or_none()
    )

    # Data for line chart: date vs score (reverse order so chart is left->right time)
    chronological = list(reversed(results))
    date_labels = [r.played_date.strftime("%Y-%m-%d") for r in chronological]
    score_values = [r.score for r in chronological]

    # Wordle-specific goodies
    wordle_metrics = None
    if game_name.lower() == "wordle":
        wordle_metrics = compute_wordle_metrics(results)

    return render_template(
        "game_detail.html",
        game_name=game_name,
        results=results,
        score_stats=score_stats,
        time_stats=time_stats,
        date_labels=date_labels,
        score_values=score_values,
        wordle_metrics=wordle_metrics,
    )


if __name__ == "__main__":
    # Local dev: `python app.py`
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=True)


