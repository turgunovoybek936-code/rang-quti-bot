import asyncio
import hashlib
import hmac
import json
import os
import sqlite3
from contextlib import asynccontextmanager
from urllib.parse import parse_qsl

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
from pydantic import BaseModel

BOT_TOKEN = os.getenv("BOT_TOKEN", "BOT_TOKENINGIZNI_SHU_YERGA_QOYING")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://onrender.com")
REF_REWARD = 20000
LEVEL_REWARD = 18600
MIN_WITHDRAW = 400000
MIN_WITHDRAW_REFS = 8
DB_PATH = "app.db"

CHANNELS: list[dict] = []

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                referrer_id INTEGER,
                ref_active INTEGER DEFAULT 0,
                balance INTEGER DEFAULT 0,
                level INTEGER DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS join_requests (
                user_id INTEGER,
                chat_id INTEGER,
                PRIMARY KEY (user_id, chat_id)
            );
            CREATE TABLE IF NOT EXISTS withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                amount INTEGER,
                card TEXT,
                status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )


def ensure_user(user_id: int, referrer_id: int | None = None) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT user_id FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        if row is None:
            valid_ref = referrer_id if referrer_id and referrer_id != user_id else None
            conn.execute(
                "INSERT INTO users (user_id, referrer_id) VALUES (?, ?)",
                (user_id, valid_ref),
            )


async def is_user_subscribed(user_id: int) -> bool:
    if not CHANNELS:
        return True
    with sqlite3.connect(DB_PATH) as conn:
        saved_requests = {
            r[0]
            for r in conn.execute(
                "SELECT chat_id FROM join_requests WHERE user_id = ?", (user_id,)
            ).fetchall()
        }

    for ch in CHANNELS:
        chat_id = ch["id"]
        if ch["type"] == "request" and chat_id in saved_requests:
            continue
        try:
            member = await bot.get_chat_member(chat_id=chat_id, user_id=user_id)
            if member.status in ("member", "administrator", "creator"):
                continue
            return False
        except Exception:
            return False
    return True


def activate_referral_if_needed(user_id: int) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT referrer_id, ref_active FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if row and row[0] and row[1] == 0:
            conn.execute(
                "UPDATE users SET ref_active = 1 WHERE user_id = ?", (user_id,)
            )
            conn.execute(
                "UPDATE users SET balance = balance + ? WHERE user_id = ?",
                (REF_REWARD, row[0]),
            )


def verify_init_data(init_data: str) -> int:
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise HTTPException(status_code=401, detail="initData hash yo'q")

    data_check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check.encode(), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(calc_hash, received_hash):
        raise HTTPException(status_code=401, detail="Noto'g'ri initData imzosi")

    user_obj = json.loads(pairs.get("user", "{}"))
    user_id = user_obj.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Foydalanuvchi topilmadi")
    return int(user_id)


@dp.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject) -> None:
    ref_id = None
    if command.args and command.args.startswith("ref_"):
        raw = command.args.removeprefix("ref_")
        if raw.isdigit():
            ref_id = int(raw)

    ensure_user(message.from_user.id, ref_id)
    name = message.from_user.first_name or "do'st"
    text = (
        f"Xush kelibsiz, {name}!\n\n"
        "Rang Quti — ranglarni ajratish o'yini:\n"
        "• Har bir bosqich uchun +18 600 so'm\n"
        "• Har bir faol do'st uchun +20 000 so'm\n"
        "• Yechib olish: 400 000 so'm va 8 ta faol do'st\n\n"
        "Pastdagi tugmani bosing va hoziroq boshlang:"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="O'yinni boshlash",
                    web_app=WebAppInfo(url=WEBAPP_URL),
                )
            ]
        ]
    )
    await message.answer(text, reply_markup=kb)


@dp.chat_join_request()
async def on_join_request(event: ChatJoinRequest) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO join_requests (user_id, chat_id) VALUES (?, ?)",
            (event.from_user.id, event.chat.id),
        )


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    await bot.delete_webhook(drop_pending_updates=True)
    polling_task = asyncio.create_task(dp.start_polling(bot))
    yield
    polling_task.cancel()
    await bot.session.close()


app = FastAPI(lifespan=lifespan)


class LevelWinBody(BaseModel):
    level: int


class WithdrawBody(BaseModel):
    card: str


@app.get("/")
async def index():
    return FileResponse("public/index.html")


@app.get("/api/state")
async def get_state(x_init_data: str = Header(...)):
    user_id = verify_init_data(x_init_data)
    ensure_user(user_id)
    subscribed = await is_user_subscribed(user_id)
    if subscribed:
        activate_referral_if_needed(user_id)

    me = await bot.get_me()
    with sqlite3.connect(DB_PATH) as conn:
        balance, level = conn.execute(
            "SELECT balance, level FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        total_refs, active_refs = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(ref_active), 0) FROM users WHERE referrer_id = ?",
            (user_id,),
        ).fetchone()

    return {
        "user_id": user_id,
        "balance": balance,
        "level": level,
        "level_reward": LEVEL_REWARD,
        "min_withdraw": MIN_WITHDRAW,
        "min_withdraw_refs": MIN_WITHDRAW_REFS,
        "subscribed": subscribed,
        "channels": CHANNELS,
        "ref_link": f"https://t.me{me.username}?start=ref_{user_id}",
        "ref_reward": REF_REWARD,
        "total_refs": total_refs,
        "active_refs": active_refs,
        "inactive_refs": total_refs - active_refs,
        "ref_earned": active_refs * REF_REWARD,
    }


@app.post("/api/check-sub")
async def check_sub(x_init_data: str = Header(...)):
    return await get_state(x_init_data)


@app.post("/api/level-win")
async def level_win(body: LevelWinBody, x_init_data: str = Header(...)):
    user_id = verify_init_data(x_init_data)
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT level, balance FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi")
        current_level, balance = row
        if body.level == current_level:
            current_level += 1
            balance += LEVEL_REWARD
            conn.execute(
                "UPDATE users SET level = ?, balance = ? WHERE user_id = ?",
                (current_level, balance, user_id),
            )
    return {"level": current_level, "balance": balance}


@app.post("/api/withdraw")
async def withdraw(body: WithdrawBody, x_init_data: str = Header(...)):
    user_id = verify_init_data(x_init_data)
    card = "".join(ch for ch in body.card if ch.isdigit())
    if len(card) != 16:
        raise HTTPException(status_code=400, detail="16 xonali karta raqamini kiriting")

    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT balance FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi")
        balance = row[0]
        active_refs = conn.execute(
            "SELECT COALESCE(SUM(ref_active), 0) FROM users WHERE referrer_id = ?",
            (user_id,),
        ).fetchone()[0]
        if balance < MIN_WITHDRAW:
            raise HTTPException(status_code=400, detail="Minimal limit: 400 000 so'm")
        if active_refs < MIN_WITHDRAW_REFS:
            raise HTTPException(status_code=400, detail="Kamida 8 ta faol do'st kerak")

        conn.execute(
            "INSERT INTO withdrawals (user_id, amount, card) VALUES (?, ?, ?)",
            (user_id, balance, card),
        )
        conn.execute("UPDATE users SET balance = 0 WHERE user_id = ?", (user_id,))
    return {"balance": 0, "amount": balance}
