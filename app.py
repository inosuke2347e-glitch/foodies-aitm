import base64
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path

from flask import (Flask, Response, abort, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from ai_model import donation_recommendation, predict_status
from product_images import IMAGES_1
from product_images2 import IMAGES_2

PRODUCT_IMAGES = {**IMAGES_1, **IMAGES_2}

app = Flask(__name__)

# Secret key comes from the environment (set it in Vercel). The random
# fallback only keeps local runs working; it is never committed.
app.secret_key = (
    os.environ.get("FOOD_WASTEGES_SECRET_KEY")
    or os.environ.get("SECRET_KEY")
    or secrets.token_hex(32)
)
app.config["SESSION_PERMANENT"] = False
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Secure cookies when hosted on Vercel (HTTPS); plain HTTP locally.
app.config["SESSION_COOKIE_SECURE"] = bool(os.environ.get("VERCEL"))

BASE_DIR = Path(__file__).resolve().parent
if os.environ.get("FOOD_WASTEGES_DB"):
    DATABASE = Path(os.environ["FOOD_WASTEGES_DB"])
elif os.environ.get("VERCEL"):
    # The project folder is read-only on Vercel; /tmp is writable.
    # It is temporary storage, so demo data can reset.
    DATABASE = Path("/tmp/food_wasteges.db")
else:
    DATABASE = BASE_DIR / "food.db"


def get_connection():
    return sqlite3.connect(DATABASE)


def create_database():
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS food (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            name TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            expiry_date TEXT NOT NULL,
            image_url TEXT
        )
        """
    )
    # Older databases have no user_id column; add it if missing.
    columns = [row[1] for row in conn.execute("PRAGMA table_info(food)")]
    if "user_id" not in columns:
        conn.execute("ALTER TABLE food ADD COLUMN user_id INTEGER")
    if "image_url" not in columns:
        conn.execute("ALTER TABLE food ADD COLUMN image_url TEXT")
    conn.commit()
    conn.close()


# Serverless hosting never runs the __main__ block, so set up at import.
create_database()


# Demo products loaded into every new account so the dashboard, alerts
# and donation advice are visible immediately. Expiry is relative to
# today, so the fresh / near-expiry / expired mix is always the same.
# Photos are served by this app at /img/<key>.jpg so they always load,
# with no external image host involved.
PRODUCT_PHOTOS = [
    (("rice",), "rice"),
    (("oil",), "oil"),
    (("orange",), "orange"),
    (("yogurt", "curd"), "yogurt"),
    (("tomato",), "tomatoes"),
    (("milk",), "milk"),
    (("banana",), "bananas"),
    (("egg",), "eggs"),
    (("bread",), "bread"),
]


def image_for(name):
    lowered = name.lower()
    for keywords, key in PRODUCT_PHOTOS:
        if any(word in lowered for word in keywords):
            return f"/img/{key}.jpg"
    return "/img/default.jpg"


@app.route("/img/<key>.jpg")
def product_image(key):
    encoded = PRODUCT_IMAGES.get(key)
    if not encoded:
        abort(404)
    response = Response(base64.b64decode(encoded), mimetype="image/jpeg")
    response.headers["Cache-Control"] = "public, max-age=604800"
    return response


DEMO_PRODUCTS = [
    ("Basmati Rice (5 kg bag)", 25, 60),
    ("Cooking Oil (1 L bottle)", 6, 90),
    ("Oranges (crate)", 30, 14),
    ("Yogurt Cups", 24, 6),
    ("Tomatoes (crate)", 15, 4),
    ("Toned Milk (500 ml packet)", 12, 2),
    ("Bananas (dozen)", 20, 1),
    ("Eggs (tray of 30)", 10, 0),
    ("Brown Bread Loaf", 8, -1),
]


def seed_demo_products(user_id):
    """Insert demo products that are not already in this account."""
    today = date.today()
    conn = get_connection()
    existing = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM food WHERE user_id = ?", (user_id,)
        )
    }
    conn.executemany(
        "INSERT INTO food (user_id, name, quantity, expiry_date, image_url) "
        "VALUES (?, ?, ?, ?, ?)",
        [
            (
                user_id,
                name,
                quantity,
                (today + timedelta(days=days)).isoformat(),
                image_for(name),
            )
            for name, quantity, days in DEMO_PRODUCTS
            if name not in existing
        ],
    )
    conn.commit()
    conn.close()


# --- CSRF protection for every form ---
def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(16)
    return session["csrf_token"]


@app.context_processor
def inject_csrf_token():
    return {"csrf_token": csrf_token}


@app.after_request
def no_stale_pages(response):
    if response.mimetype == "text/html":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.before_request
def check_csrf():
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(sent, expected):
            abort(400, "Invalid or missing form token. Go back and try again.")


def login_required(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        return function(*args, **kwargs)

    return wrapper


def parse_food_form(expiry_field):
    """Validate add/edit input on the server. Returns (values, error)."""
    name = request.form.get("name", "").strip()
    quantity_raw = request.form.get("quantity", "").strip()
    expiry = request.form.get(expiry_field, "").strip()

    if not name:
        return None, "Food name is required."
    if len(name) > 120:
        return None, "Food name is too long."
    try:
        quantity = int(quantity_raw)
    except ValueError:
        return None, "Quantity must be a whole number."
    if quantity < 1:
        return None, "Quantity must be at least 1."
    try:
        datetime.strptime(expiry, "%Y-%m-%d")
    except ValueError:
        return None, "Expiry date is not valid."
    return (name, quantity, expiry), None


@app.route("/")
def index():
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    error = None

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if len(username) < 3:
            error = "Username must contain at least 3 characters."
        elif len(password) < 8:
            error = "Password must contain at least 8 characters."
        elif not any(char.isupper() for char in password):
            error = "Password must contain one capital letter."
        elif not any(char.islower() for char in password):
            error = "Password must contain one small letter."
        elif not any(char.isdigit() for char in password):
            error = "Password must contain one number."
        elif not any(not char.isalnum() for char in password):
            error = "Password must contain one special character."
        elif password != confirm_password:
            error = "Passwords do not match."
        else:
            conn = get_connection()
            exists = conn.execute(
                "SELECT id FROM users WHERE username = ?", (username,)
            ).fetchone()
            if exists:
                error = "Username already exists."
                conn.close()
            else:
                cursor = conn.execute(
                    "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                    (username, generate_password_hash(password)),
                )
                conn.commit()
                user_id = cursor.lastrowid
                conn.close()
                seed_demo_products(user_id)
                session.clear()
                session["user_id"] = user_id
                session["username"] = username
                csrf_token()
                return redirect(url_for("welcome"))

    return render_template("register.html", error=error)


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("welcome"))

    error = None

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        conn = get_connection()
        user = conn.execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        conn.close()

        if user and check_password_hash(user[2], password):
            session.clear()
            session["user_id"] = user[0]
            session["username"] = user[1]
            csrf_token()
            return redirect(url_for("welcome"))

        error = "Incorrect username or password."

    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/welcome")
@login_required
def welcome():
    return render_template("home.html")


@app.route("/reports")
@login_required
def reports():
    conn = get_connection()
    food_items = conn.execute(
        "SELECT id, name, quantity, expiry_date FROM food "
        "WHERE user_id = ? ORDER BY expiry_date ASC",
        (session["user_id"],),
    ).fetchall()
    conn.close()

    if not food_items:
        seed_demo_products(session["user_id"])
        return redirect(url_for("reports"))

    today_date = date.today()
    status_order = ["Fresh", "Near Expiry", "Expired"]
    counts = {status: 0 for status in status_order}
    quantities = {status: 0 for status in status_order}
    # Expiry timeline: expired, today, next 6 days, later.
    timeline = [("Expired", 0), ("Today", 0)]
    timeline += [
        ((today_date + timedelta(days=day)).strftime("%a %d"), 0)
        for day in range(1, 7)
    ]
    timeline.append(("Later", 0))
    timeline = [list(bucket) for bucket in timeline]
    donate_items = []
    expired_items = []

    for item in food_items:
        expiry = date.fromisoformat(item[3])
        days_left = (expiry - today_date).days
        status = predict_status(days_left)
        donation = donation_recommendation(days_left, item[2])
        counts[status] += 1
        quantities[status] += item[2]
        if days_left < 0:
            timeline[0][1] += 1
            expired_items.append((item[1], item[2], -days_left, image_for(item[1])))
        elif days_left <= 6:
            timeline[days_left + 1][1] += 1
        else:
            timeline[-1][1] += 1
        if donation.startswith(("Donate Soon", "Consider Donation")):
            donate_items.append((item[1], item[2], days_left, donation, image_for(item[1])))

    total_items = len(food_items)
    total_quantity = sum(quantities.values())
    max_bucket = max((bucket[1] for bucket in timeline), default=0) or 1
    for bucket in timeline:
        bucket.append(round(bucket[1] / max_bucket * 100))

    # Donut chart segments (SVG circle, radius 70).
    circumference = 439.82
    colours = {"Fresh": "#4cc38a", "Near Expiry": "#e8a33d", "Expired": "#e05d4f"}
    segments = []
    offset = 0.0
    for status in status_order:
        share = counts[status] / total_items if total_items else 0
        length = share * circumference
        segments.append(
            {
                "status": status,
                "count": counts[status],
                "quantity": quantities[status],
                "percent": round(share * 100),
                "colour": colours[status],
                "dash": f"{length:.1f} {circumference - length:.1f}",
                "offset": f"{-offset:.1f}",
            }
        )
        offset += length

    return render_template(
        "reports.html",
        username=session.get("username"),
        generated=today_date.strftime("%d %B %Y"),
        total_items=total_items,
        total_quantity=total_quantity,
        segments=segments,
        timeline=timeline,
        donate_items=donate_items,
        donate_quantity=sum(item[1] for item in donate_items),
        expired_items=expired_items,
        expired_quantity=quantities["Expired"],
        waste_percent=(
            round(quantities["Expired"] / total_quantity * 100)
            if total_quantity
            else 0
        ),
    )


@app.route("/load-demo", methods=["POST"])
@login_required
def load_demo():
    seed_demo_products(session["user_id"])
    return redirect(url_for("dashboard"))


@app.route("/dashboard", methods=["GET", "POST"])
@login_required
def dashboard():
    error = None

    if request.method == "POST":
        values, error = parse_food_form("expiry")
        if values:
            name, quantity, expiry = values
            conn = get_connection()
            conn.execute(
                "INSERT INTO food (user_id, name, quantity, expiry_date, image_url) "
                "VALUES (?, ?, ?, ?, ?)",
                (session["user_id"], name, quantity, expiry, image_for(name)),
            )
            conn.commit()
            conn.close()
            return redirect(url_for("dashboard"))

    conn = get_connection()
    food_items = conn.execute(
        "SELECT id, name, quantity, expiry_date, image_url FROM food "
        "WHERE user_id = ? ORDER BY expiry_date ASC, id ASC",
        (session["user_id"],),
    ).fetchall()
    conn.close()

    # Empty inventory: load demo products so the app always shows data.
    if not food_items:
        seed_demo_products(session["user_id"])
        return redirect(url_for("dashboard"))

    today_date = date.today()
    today = today_date.isoformat()
    warning_date = (today_date + timedelta(days=7)).isoformat()

    items = []
    near_expiry = 0
    expired = 0
    donate_soon = 0
    notifications = []

    for item in food_items:
        try:
            expiry_date = datetime.strptime(item[3], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            continue
        days_left = (expiry_date - today_date).days
        ai_status = predict_status(days_left)
        donation = donation_recommendation(days_left, item[2])
        items.append(tuple(item[:4]) + (ai_status, donation, days_left, image_for(item[1])))

        if ai_status == "Near Expiry":
            near_expiry += 1
            notifications.append(item[1] + " is nearing expiry.")
        elif ai_status == "Expired":
            expired += 1
            notifications.append(item[1] + " is expired.")
        if donation.startswith(("Donate Soon", "Consider Donation")):
            donate_soon += 1

    total_items = len(items)
    search = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "").strip()
    if search:
        items = [i for i in items if search.lower() in i[1].lower()]
    if status_filter in ("Fresh", "Near Expiry", "Expired"):
        items = [i for i in items if i[4] == status_filter]

    return render_template(
        "index.html",
        items=items,
        total_items=total_items,
        donate_soon=donate_soon,
        search=search,
        status_filter=status_filter,
        today=today,
        warning_date=warning_date,
        near_expiry=near_expiry,
        expired=expired,
        notifications=notifications,
        username=session.get("username"),
        error=error,
    )


@app.route("/delete/<int:food_id>", methods=["POST"])
@login_required
def delete_food(food_id):
    conn = get_connection()
    conn.execute(
        "DELETE FROM food WHERE id = ? AND user_id = ?",
        (food_id, session["user_id"]),
    )
    conn.commit()
    conn.close()
    return redirect(url_for("dashboard"))


@app.route("/edit/<int:food_id>", methods=["GET", "POST"])
@login_required
def edit_food(food_id):
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    food = conn.execute(
        "SELECT id, name, quantity, expiry_date, image_url FROM food "
        "WHERE id = ? AND user_id = ?",
        (food_id, session["user_id"]),
    ).fetchone()

    if food is None:
        conn.close()
        return redirect(url_for("dashboard"))

    error = None
    if request.method == "POST":
        values, error = parse_food_form("expiry_date")
        if values:
            name, quantity, expiry = values
            conn.execute(
                "UPDATE food SET name=?, quantity=?, expiry_date=? "
                "WHERE id=? AND user_id=?",
                (name, quantity, expiry, food_id, session["user_id"]),
            )
            conn.commit()
            conn.close()
            return redirect(url_for("dashboard"))

    conn.close()
    return render_template("edit.html", food=food, error=error)


if __name__ == "__main__":
    app.run(debug=False)
