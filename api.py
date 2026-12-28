import os
import hmac
import json
import hashlib
import sqlite3
import time
from urllib.parse import parse_qsl
from flask import Flask, request, jsonify

app = Flask(__name__)

TOKEN = os.getenv("BOT_TOKEN")
DB = os.path.expanduser("~/lucky_rewards/lucky.db")
ALLOWED_ORIGIN = "https://amir14012.github.io"

def get_user(init_data):
    if not TOKEN or not init_data:
        return None

    data = dict(parse_qsl(init_data))
    received_hash = data.pop("hash", None)

    if not received_hash:
        return None

    check_string = "\n".join(
        f"{k}={v}" for k, v in sorted(data.items())
    )

    secret = hmac.new(
        b"WebAppData", TOKEN.encode(), hashlib.sha256
    ).digest()

    calculated_hash = hmac.new(
        secret, check_string.encode(), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        return None

    try:
        if time.time() - int(data.get("auth_date", "0")) > 86400:
            return None
        user = json.loads(data["user"])
        return user
    except (ValueError, KeyError, TypeError):
        return None

@app.after_request
def cors(response):
    origin = request.headers.get("Origin")
    if origin == ALLOWED_ORIGIN:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    return response

@app.route("/api/me", methods=["POST", "OPTIONS"])
def me():
    if request.method == "OPTIONS":
        return "", 204

    body = request.get_json(silent=True) or {}
    user = get_user(body.get("initData", ""))

    if not user:
        return jsonify({"error": "Invalid Telegram session"}), 401

    with sqlite3.connect(DB) as conn:
        row = conn.execute(
            "SELECT points, spins FROM users WHERE telegram_id=?",
            (user["id"],)
        ).fetchone()

    if not row:
        return jsonify({"error": "User not found"}), 404

    return jsonify({"points": row[0], "spins": row[1]})

@app.route("/health")
def health():
    return jsonify({"status": "ok"})

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000)
