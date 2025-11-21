import os
from datetime import datetime, date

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
        return None  # could log or handle differently

    if len(parts) == 2:
        m, s = parts
        return m * 60 + s
    elif len(parts) == 3:
        h, m, s = parts
        return h * 3600 + m * 60 + s
    else:
        return None


@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        game_name = request.form.get("game_name", "").strip()
        score_raw = request.form.get("score", "").strip()
        time_raw = request.form.get("time", "").strip()
        date_raw = request.form.get("played_date", "").strip()

        if not game_name or not score_raw:
            # Very simple validation; you can improve with flash messages.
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

        return redirect(url_for("index"))

    # GET: show latest results
    results = GameResult.query.order_by(GameResult.played_date.desc(),
                                        GameResult.created_at.desc()).all()
    return render_template("index.html", results=results)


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

    return render_template(
        "stats.html",
        score_stats=score_stats,
        time_stats=time_stats,
        recent_counts=recent_counts,
    )


if __name__ == "__main__":
    # Local dev: `python app.py`
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=True)
