
import os
import hmac
import json
import hashlib
import time
import secrets
import re
from urllib.parse import parse_qsl

import psycopg
from flask import Flask, request, jsonify

app = Flask(__name__)

TOKEN = os.getenv("BOT_TOKEN")
DATABASE_URL = os.getenv("DATABASE_URL")
ALLOWED_ORIGIN = "https://amir14012.github.io"

BOT_USERNAME = "LuckySpinHubBot"
APP_SHORT_NAME = "luckyspin"

SPIN_COST = 50
INVITER_REWARD = 100
INVITEE_REWARD = 50

# Withdrawal settings
WITHDRAWAL_ASSET = "GRAM"
WITHDRAWAL_NETWORK = "TON"

PRIZES = [
    {
        "id": "coins_30", "type": "coin",
        "name": "30 Coins", "amount": 30,
        "weight": 30, "enabled": True
    },
    {
        "id": "coins_50", "type": "coin",
        "name": "50 Coins", "amount": 50,
        "weight": 10, "enabled": True
    },
    {
        "id": "coins_100", "type": "coin",
        "name": "100 Coins", "amount": 100,
        "weight": 2, "enabled": True
    },
    {
        "id": "gram", "type": "token",
        "name": "GRAM", "amount": "0.01",
        "weight": 0, "enabled": False
    },
    {
        "id": "not", "type": "token",
        "name": "NOT", "amount": "20",
        "weight": 0, "enabled": False
    },
    {
        "id": "dogs", "type": "token",
        "name": "DOGS", "amount": "200",
        "weight": 0, "enabled": False
    },
    {
        "id": "cati", "type": "token",
        "name": "CATI", "amount": "0.1",
        "weight": 0, "enabled": False
    },
    {
        "id": "usdt", "type": "token",
        "name": "USDT", "amount": "0.001",
        "weight": 0, "enabled": False
    },
    {
        "id": "empty", "type": "none",
        "name": "No Prize", "amount": 0,
        "weight": 58, "enabled": True
    }
]


def get_connection():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured")

    return psycopg.connect(DATABASE_URL)


def get_telegram_data(init_data):
    if not TOKEN or not init_data:
        return None, None

    try:
        data = dict(parse_qsl(init_data))
        received_hash = data.pop("hash", None)

        if not received_hash:
            return None, None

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
            return None, None

        auth_date = int(data.get("auth_date", "0"))

        if time.time() - auth_date > 86400:
            return None, None

        if auth_date > time.time() + 60:
            return None, None

        user = json.loads(data["user"])

        if not isinstance(user.get("id"), int):
            return None, None

        start_param = data.get("start_param", "")

        return user, start_param

    except (ValueError, KeyError, TypeError):
        return None, None


def authenticated_data():
    body = request.get_json(silent=True) or {}
    return get_telegram_data(body.get("initData", ""))


def authenticated_user():
    user, _ = authenticated_data()
    return user


def get_inviter_id(start_param):
    if not isinstance(start_param, str):
        return None

    match = re.fullmatch(r"ref_([0-9]{1,19})", start_param)

    if not match:
        return None

    try:
        inviter_id = int(match.group(1))

        if inviter_id <= 0 or inviter_id > 9223372036854775807:
            return None

        return inviter_id

    except ValueError:
        return None


def valid_ton_address(address):
    if not isinstance(address, str):
        return False

    address = address.strip()

    # Friendly TON address
    if re.fullmatch(
        r"(EQ|UQ|kQ|0Q)[A-Za-z0-9_-]{46}",
        address
    ):
        return True

    # Raw TON address
    if re.fullmatch(
        r"(0|-1):[0-9a-fA-F]{64}",
        address
    ):
        return True

    return False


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

        conn.execute("""
            CREATE TABLE IF NOT EXISTS spin_history (
                id BIGSERIAL PRIMARY KEY,
                telegram_id BIGINT NOT NULL,
                prize_id TEXT NOT NULL,
                prize_type TEXT NOT NULL,
                prize_name TEXT NOT NULL,
                prize_amount TEXT NOT NULL,
                created_at TIMESTAMPTZ DEFAULT NOW()
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS referrals (
                id BIGSERIAL PRIMARY KEY,
                inviter_id BIGINT NOT NULL,
                invitee_id BIGINT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TIMESTAMPTZ DEFAULT NOW(),
                rewarded_at TIMESTAMPTZ,
                CHECK (inviter_id <> invitee_id),
                CHECK (status IN ('pending', 'completed'))
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
            referrals_inviter_idx
            ON referrals (inviter_id)
        """)

        # New withdrawal table.
        # Existing tables and user balances remain untouched.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS withdrawal_requests (
                id BIGSERIAL PRIMARY KEY,
                telegram_id BIGINT NOT NULL,
                amount_points INTEGER NOT NULL,
                asset TEXT NOT NULL DEFAULT 'GRAM',
                network TEXT NOT NULL DEFAULT 'TON',
                wallet_address TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TIMESTAMPTZ DEFAULT NOW(),
                updated_at TIMESTAMPTZ DEFAULT NOW(),
                CHECK (amount_points > 0),
                CHECK (asset = 'GRAM'),
                CHECK (network = 'TON'),
                CHECK (
                    status IN (
                        'pending',
                        'approved',
                        'rejected',
                        'paid'
                    )
                )
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
            withdrawal_user_idx
            ON withdrawal_requests (telegram_id, created_at DESC)
        """)

        # One pending request per user.
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
            one_pending_withdrawal_per_user
            ON withdrawal_requests (telegram_id)
            WHERE status = 'pending'
        """)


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


def choose_prize():
    active = [
        prize for prize in PRIZES
        if prize["enabled"] and prize["weight"] > 0
    ]

    total_weight = sum(prize["weight"] for prize in active)

    if total_weight <= 0:
        raise RuntimeError("No active prizes configured")

    number = secrets.randbelow(total_weight)

    for prize in active:
        number -= prize["weight"]

        if number < 0:
            return prize

    raise RuntimeError("Prize selection failed")


def register_new_user(conn, user, start_param):
    user_id = user["id"]

    inserted = conn.execute("""
        INSERT INTO users (telegram_id, username)
        VALUES (%s, %s)
        ON CONFLICT (telegram_id) DO NOTHING
        RETURNING telegram_id
    """, (user_id, user.get("username", ""))).fetchone()

    if not inserted:
        return

    inviter_id = get_inviter_id(start_param)

    if not inviter_id or inviter_id == user_id:
        return

    inviter = conn.execute("""
        SELECT telegram_id
        FROM users
        WHERE telegram_id = %s
    """, (inviter_id,)).fetchone()

    if not inviter:
        return

    conn.execute("""
        INSERT INTO referrals (
            inviter_id, invitee_id, status
        )
        VALUES (%s, %s, 'pending')
        ON CONFLICT (invitee_id) DO NOTHING
    """, (inviter_id, user_id))


@app.route("/api/me", methods=["POST", "OPTIONS"])
def me():
    if request.method == "OPTIONS":
        return "", 204

    user, start_param = authenticated_data()

    if not user:
        return jsonify({"error": "Invalid Telegram session"}), 401

    with get_connection() as conn:
        register_new_user(conn, user, start_param)

        row = conn.execute("""
            SELECT points, spins
            FROM users
            WHERE telegram_id = %s
        """, (user["id"],)).fetchone()

        referral_count = conn.execute("""
            SELECT COUNT(*)
            FROM referrals
            WHERE inviter_id = %s
              AND status = 'completed'
        """, (user["id"],)).fetchone()[0]

        pending_count = conn.execute("""
            SELECT COUNT(*)
            FROM referrals
            WHERE inviter_id = %s
              AND status = 'pending'
        """, (user["id"],)).fetchone()[0]

        reserved_points = conn.execute("""
            SELECT COALESCE(SUM(amount_points), 0)
            FROM withdrawal_requests
            WHERE telegram_id = %s
              AND status = 'pending'
        """, (user["id"],)).fetchone()[0]

    invite_code = f"ref_{user['id']}"

    invite_link = (
        f"https://t.me/{BOT_USERNAME}/"
        f"{APP_SHORT_NAME}?startapp={invite_code}"
    )

    return jsonify({
        "points": row[0],
        "spins": row[1],
        "available_points": max(0, row[0] - reserved_points),
        "reserved_withdrawal_points": reserved_points,

        "completed_referrals": referral_count,
        "referrals": referral_count,
        "pending_referrals": pending_count,

        "referral_code": invite_code,
        "referral_link": invite_link
    })


@app.route("/api/spin", methods=["POST", "OPTIONS"])
def spin():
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
            FOR UPDATE
        """, (user["id"],)).fetchone()

        points, spins = row

        reserved_points = conn.execute("""
            SELECT COALESCE(SUM(amount_points), 0)
            FROM withdrawal_requests
            WHERE telegram_id = %s
              AND status = 'pending'
        """, (user["id"],)).fetchone()[0]

        available_points = points - reserved_points

        if available_points < SPIN_COST:
            return jsonify({
                "error": "Not enough available points",
                "points": points,
                "available_points": max(0, available_points),
                "spins": spins
            }), 400

        prize = choose_prize()

        coin_reward = (
            int(prize["amount"])
            if prize["type"] == "coin"
            else 0
        )

        new_points = points - SPIN_COST + coin_reward
        new_spins = spins + 1

        conn.execute("""
            UPDATE users
            SET points = %s, spins = %s
            WHERE telegram_id = %s
        """, (new_points, new_spins, user["id"]))

        conn.execute("""
            INSERT INTO spin_history (
                telegram_id,
                prize_id,
                prize_type,
                prize_name,
                prize_amount
            )
            VALUES (%s, %s, %s, %s, %s)
        """, (
            user["id"],
            prize["id"],
            prize["type"],
            prize["name"],
            str(prize["amount"])
        ))

        referral = conn.execute("""
            UPDATE referrals
            SET status = 'completed',
                rewarded_at = NOW()
            WHERE invitee_id = %s
              AND status = 'pending'
            RETURNING inviter_id
        """, (user["id"],)).fetchone()

        referral_reward = 0

        if referral:
            inviter_id = referral[0]

            new_points += INVITEE_REWARD

            conn.execute("""
                UPDATE users
                SET points = points + %s
                WHERE telegram_id = %s
            """, (INVITEE_REWARD, user["id"]))

            conn.execute("""
                UPDATE users
                SET points = points + %s
                WHERE telegram_id = %s
            """, (INVITER_REWARD, inviter_id))

            referral_reward = INVITEE_REWARD

    return jsonify({
        "success": True,
        "reward": coin_reward,
        "referral_reward": referral_reward,
        "prize": {
            "id": prize["id"],
            "type": prize["type"],
            "name": prize["name"],
            "amount": prize["amount"]
        },
        "points": new_points,
        "spins": new_spins
    })


@app.route("/api/withdrawals", methods=["POST", "OPTIONS"])
def withdrawals():
    if request.method == "OPTIONS":
        return "", 204

    user = authenticated_user()

    if not user:
        return jsonify({"error": "Invalid Telegram session"}), 401

    data = request.get_json(silent=True) or {}

    amount = data.get("amount_points")
    wallet_address = data.get("wallet_address", "")

    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        return jsonify({
            "error": "Enter a valid points amount."
        }), 400

    if not isinstance(wallet_address, str):
        return jsonify({
            "error": "Invalid wallet address."
        }), 400

    wallet_address = wallet_address.strip()

    if not valid_ton_address(wallet_address):
        return jsonify({
            "error": "Invalid TON network wallet address."
        }), 400

    with get_connection() as conn:

        row = conn.execute("""
            SELECT points
            FROM users
            WHERE telegram_id = %s
            FOR UPDATE
        """, (user["id"],)).fetchone()

        if not row:
            return jsonify({
                "error": "User account not found."
            }), 404

        points = row[0]

        reserved = conn.execute("""
            SELECT COALESCE(SUM(amount_points), 0)
            FROM withdrawal_requests
            WHERE telegram_id = %s
              AND status = 'pending'
        """, (user["id"],)).fetchone()[0]

        available = points - reserved

        if amount > available:
            return jsonify({
                "error": "Not enough available points.",
                "points": points,
                "available_points": max(0, available)
            }), 400

        existing = conn.execute("""
            SELECT id
            FROM withdrawal_requests
            WHERE telegram_id = %s
              AND status = 'pending'
            LIMIT 1
        """, (user["id"],)).fetchone()

        if existing:
            return jsonify({
                "error": "You already have a pending withdrawal request."
            }), 409

        created = conn.execute("""
            INSERT INTO withdrawal_requests (
                telegram_id,
                amount_points,
                asset,
                network,
                wallet_address,
                status
            )
            VALUES (%s, %s, %s, %s, %s, 'pending')
            RETURNING id, created_at
        """, (
            user["id"],
            amount,
            WITHDRAWAL_ASSET,
            WITHDRAWAL_NETWORK,
            wallet_address
        )).fetchone()

        request_id, created_at = created

    return jsonify({
        "success": True,
        "message": "Withdrawal request submitted.",
        "request": {
            "id": request_id,
            "amount_points": amount,
            "asset": WITHDRAWAL_ASSET,
            "network": WITHDRAWAL_NETWORK,
            "wallet_address": wallet_address,
            "status": "pending",
            "created_at": created_at.isoformat()
        }
    }), 201


@app.route("/api/withdrawals/list", methods=["POST", "OPTIONS"])
def withdrawal_list():
    if request.method == "OPTIONS":
        return "", 204

    user = authenticated_user()

    if not user:
        return jsonify({"error": "Invalid Telegram session"}), 401

    with get_connection() as conn:
        rows = conn.execute("""
            SELECT
                id,
                amount_points,
                asset,
                network,
                wallet_address,
                status,
                created_at
            FROM withdrawal_requests
            WHERE telegram_id = %s
            ORDER BY created_at DESC
            LIMIT 20
        """, (user["id"],)).fetchall()

    requests_list = []

    for row in rows:
        requests_list.append({
            "id": row[0],
            "amount_points": row[1],
            "asset": row[2],
            "network": row[3],
            "wallet_address": row[4],
            "status": row[5],
            "created_at": row[6].isoformat()
        })

    return jsonify({
        "success": True,
        "requests": requests_list
    })


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
