
import os
import hmac
import json
import hashlib
import time
import secrets
from urllib.parse import parse_qsl

import psycopg
from flask import Flask, request, jsonify

app = Flask(__name__)

TOKEN = os.getenv("BOT_TOKEN")
DATABASE_URL = os.getenv("DATABASE_URL")
ALLOWED_ORIGIN = "https://amir14012.github.io"

REWARDS = [10, 20, 30, 50, 100, 200]
SPIN_COST = 50


def get_user(init_data):
    if not TOKEN or not init_data:
        return None

    try:
        data = dict(parse_qsl(init_data))
        received_hash = data.pop("hash", None)

        if not received_hash:
            return None

        check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(data.items())
        )

        secret = hmac.new(
            b"WebAppData",
            TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret,
            check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            return None

        auth_date = int(data.get("auth_date", "0"))

        if time.time() - auth_date > 86400 or auth_date > time.time() + 60:
            return None

        user = json.loads(data["user"])

        if not isinstance(user.get("id"), int):
            return None

        return user

    except (ValueError, KeyError, TypeError):
        return None


def get_connection():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured")

    return psycopg.connect(DATABASE_URL)


def init_database():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                telegram_id BIGINT PRIMARY KEY,
                username TEXT DEFAULT '',
                points INTEGER NOT NULL DEFAULT 250,
                spins INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMPTZ DEFAULT NOW()
            )
        """)


# Ensure the table exists when the server starts.
init_database()


@app.after_request
def cors(response):
    origin = request.headers.get("Origin")

    if origin == ALLOWED_ORIGIN:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        response.headers["Vary"] = "Origin"

    return response


def authenticated_user():
    body = request.get_json(silent=True) or {}
    return get_user(body.get("initData", ""))


@app.route("/api/me", methods=["POST", "OPTIONS"])
def me():
    if request.method == "OPTIONS":
        return "", 204

    user = authenticated_user()

    if not user:
        return jsonify({"error": "Invalid Telegram session"}), 401

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO users (telegram_id, username)
            VALUES (%s, %s)
            ON CONFLICT (telegram_id) DO NOTHING
        """, (user["id"], user.get("username", "")))

        row = conn.execute("""
            SELECT points, spins
            FROM users
            WHERE telegram_id = %s
        """, (user["id"],)).fetchone()

    return jsonify({
        "points": row[0],
        "spins": row[1]
    })


@app.route("/api/spin", methods=["POST", "OPTIONS"])
def spin():
    if request.method == "OPTIONS":
        return "", 204

    user = authenticated_user()

    if not user:
        return jsonify({"error": "Invalid Telegram session"}), 401

    reward = secrets.choice(REWARDS)

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO users (telegram_id, username)
            VALUES (%s, %s)
            ON CONFLICT (telegram_id) DO NOTHING
        """, (user["id"], user.get("username", "")))

        row = conn.execute("""
            SELECT points, spins
            FROM users
            WHERE telegram_id = %s
            FOR UPDATE
        """, (user["id"],)).fetchone()

        points, spins = row

        if points < SPIN_COST:
            return jsonify({
                "error": "Not enough points",
                "points": points,
                "spins": spins
            }), 400

        new_points = points - SPIN_COST + reward
        new_spins = spins + 1

        conn.execute("""
            UPDATE users
            SET points = %s, spins = %s
            WHERE telegram_id = %s
        """, (new_points, new_spins, user["id"]))

    return jsonify({
        "success": True,
        "reward": reward,
        "points": new_points,
        "spins": new_spins
    })


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
