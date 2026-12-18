import asyncio
import hashlib
import hmac
import json
import os
import sqlite3
from contextlib import asynccontextmanager
from urllib.parse import parse_qsl, quote

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.filters.command import CommandObject
from aiogram.types import (
    ChatJoinRequest,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
DB_PATH = os.getenv("DB_PATH", "rang_quti.db")
LEVEL_REWARD = int(os.getenv("LEVEL_REWARD", "500"))
REF_REWARD = int(os.getenv("REF_REWARD", "1000"))
MIN_WITHDRAW = int(os.getenv("MIN_WITHDRAW", "10000"))

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN muhit o'zgaruvchisi kiritilmagan")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
BOT_USERNAME = ""


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                first_name TEXT DEFAULT '',
                username TEXT DEFAULT '',
                balance INTEGER DEFAULT 0,
                level INTEGER DEFAULT 1,
                referrer_id INTEGER,
                referrals INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                card TEXT NOT NULL,
                status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )


def ensure_user(
    user_id: int,
    first_name: str = "",
    username: str = "",
    referrer_id: int | None = None,
) -> sqlite3.Row:
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        if row is None:
            valid_ref = (
                referrer_id
                if referrer_id and referrer_id != user_id
                else None
            )
            if valid_ref:
                ref_row = conn.execute(
                    "SELECT user_id FROM users WHERE user_id = ?", (valid_ref,)
                ).fetchone()
                if ref_row:
                    conn.execute(
                        """
                        UPDATE users
                        SET balance = balance + ?, referrals = referrals + 1
                        WHERE user_id = ?
                        """,
                        (REF_REWARD, valid_ref),
                    )
                else:
                    valid_ref = None
            conn.execute(
                """
                INSERT INTO users (user_id, first_name, username, referrer_id)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, first_name or "", username or "", valid_ref),
            )
            row = conn.execute(
                "SELECT * FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
        return row


def verify_init_data(init_data: str) -> dict:
    if not init_data:
        raise HTTPException(status_code=401, detail="Telegram ma'lumoti topilmadi")

    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise HTTPException(status_code=401, detail="Noto'g'ri imzo")

    data_check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(
        b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256
    ).digest()
    calc_hash = hmac.new(
        secret_key, data_check.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calc_hash, received_hash):
        raise HTTPException(status_code=401, detail="Imzo tasdiqlanmadi")

    user_raw = pairs.get("user")
    if not user_raw:
        raise HTTPException(status_code=401, detail="Foydalanuvchi topilmadi")
    return json.loads(user_raw)


def user_payload(row: sqlite3.Row) -> dict:
    uid = row["user_id"]
    ref_base = "https://" + "t.me" + "/"
    ref_link = (
        f"{ref_base}{BOT_USERNAME}?start={quote(str(uid))}"
        if BOT_USERNAME
        else ""
    )
    return {
        "user_id": uid,
        "first_name": row["first_name"],
        "balance": row["balance"],
        "level": row["level"],
        "referrals": row["referrals"],
        "ref_link": ref_link,
        "min_withdraw": MIN_WITHDRAW,
        "level_reward": LEVEL_REWARD,
        "ref_reward": REF_REWARD,
    }


@dp.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject) -> None:
    ref_id = None
    if command.args and command.args.isdigit():
        ref_id = int(command.args)

    u = message.from_user
    if u:
        ensure_user(u.id, u.first_name, u.username or "", ref_id)

    buttons = []
    if WEBAPP_URL:
        buttons.append(
            [
                InlineKeyboardButton(
                    text="Rang Quti o'yinini ochish",
                    web_app=WebAppInfo(url=WEBAPP_URL),
                )
            ]
        )
    kb = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
    await message.answer(
        "Rang Quti o'yiniga xush kelibsiz! Ranglarni ajrating va ball to'plang.",
        reply_markup=kb,
    )


@dp.chat_join_request()
async def on_join_request(event: ChatJoinRequest) -> None:
    try:
        await event.approve()
    except Exception:
        pass


@asynccontextmanager
async def lifespan(_: FastAPI):
    global BOT_USERNAME
    init_db()
    me = await bot.get_me()
    BOT_USERNAME = me.username or ""
    polling_task = asyncio.create_task(dp.start_polling(bot))
    try:
        yield
    finally:
        polling_task.cancel()
        try:
            await polling_task
        except asyncio.CancelledError:
            pass
        await bot.session.close()


app = FastAPI(lifespan=lifespan)
os.makedirs("public", exist_ok=True)
app.mount("/public", StaticFiles(directory="public"), name="public")


class LevelCompleteBody(BaseModel):
    level: int


class WithdrawBody(BaseModel):
    card: str


@app.get("/")
async def index() -> FileResponse:
    return FileResponse("public/index.html")


@app.get("/api/me")
async def api_me(x_init_data: str = Header(default="")) -> dict:
    tg_user = verify_init_data(x_init_data)
    row = ensure_user(
        int(tg_user["id"]),
        tg_user.get("first_name", ""),
        tg_user.get("username", ""),
    )
    return user_payload(row)


@app.post("/api/level-complete")
async def api_level_complete(
    body: LevelCompleteBody,
    x_init_data: str = Header(default=""),
) -> dict:
    tg_user = verify_init_data(x_init_data)
    uid = int(tg_user["id"])
    row = ensure_user(
        uid, tg_user.get("first_name", ""), tg_user.get("username", "")
    )

    if body.level != row["level"]:
        return user_payload(row)

    with db() as conn:
        conn.execute(
            """
            UPDATE users
            SET level = level + 1, balance = balance + ?
            WHERE user_id = ?
            """,
            (LEVEL_REWARD, uid),
        )
        updated = conn.execute(
            "SELECT * FROM users WHERE user_id = ?", (uid,)
        ).fetchone()
    return user_payload(updated)


@app.post("/api/withdraw")
async def api_withdraw(
    body: WithdrawBody,
    x_init_data: str = Header(default=""),
) -> dict:
    tg_user = verify_init_data(x_init_data)
    uid = int(tg_user["id"])
    card = "".join(ch for ch in body.card if ch.isdigit())
    if len(card) != 16:
        raise HTTPException(
            status_code=400, detail="Karta raqami 16 ta raqamdan iborat bo'lsin"
        )

    with db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE user_id = ?", (uid,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi")

        amount = int(row["balance"])
        if amount < MIN_WITHDRAW:
            raise HTTPException(
                status_code=400,
                detail=f"Minimal yechish summasi {MIN_WITHDRAW:,} so'm",
            )

        conn.execute("UPDATE users SET balance = 0 WHERE user_id = ?", (uid,))
        conn.execute(
            "INSERT INTO withdrawals (user_id, amount, card) VALUES (?, ?, ?)",
            (uid, amount, card),
        )
        updated = conn.execute(
            "SELECT * FROM users WHERE user_id = ?", (uid,)
        ).fetchone()

    if ADMIN_ID:
        try:
            await bot.send_message(
                ADMIN_ID,
                f"Yangi yechish so'rovi:\nID: {uid}\nSumma: {amount:,} so'm\nKarta: {card}",
            )
        except Exception:
            pass

    return user_payload(updated)
