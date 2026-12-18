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
from pydantic import BaseModel

PROTO = "https:" + "/" + "/"
APP_HOST = "rang-quti-bot" + "." + "onrender" + "." + "com"
TG_HOST = "t" + "." + "me"

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", PROTO + APP_HOST).strip()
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
                level INTEGER DEFAULT 1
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
                status TEXT DEFAULT 'pending'
            );
            """
        )


def ensure_user(user_id: int, referrer_id: int | None = None) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT 1 FROM users WHERE user_id = ?", (user_id,)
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
        rows = conn.execute(
            "SELECT chat_id FROM join_requests WHERE user_id = ?", (user_id,)
        ).fetchall()
        saved = {chat_id for (chat_id,) in rows}
    for ch in CHANNELS:
        if ch["type"] == "request" and ch["id"] in saved:
            continue
        try:
            member = await bot.get_chat_member(chat_id=ch["id"], user_id=user_id)
            if member.status not in ("member", "administrator", "creator"):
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
        if row is None:
            return
        ref_id, ref_active = row
        if ref_id and ref_active == 0:
            conn.execute(
                "UPDATE users SET ref_active = 1 WHERE user_id = ?", (user_id,)
            )
            conn.execute(
                "UPDATE users SET balance = balance + ? WHERE user_id = ?",
                (REF_REWARD, ref_id),
            )


def verify_init_data(init_data: str) -> int:
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise HTTPException(status_code=401, detail="Hash yo'q")
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc_hash, received_hash):
        raise HTTPException(status_code=401, detail="Noto'g'ri imzo")
    user_id = json.loads(pairs.get("user", "{}")).get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Foydalanuvchi topilmadi")
    return int(user_id)


@dp.message(CommandStart())
async def cmd_start(msg: Message, command: CommandObject) -> None:
    ref_id = None
    if command.args and command.args.startswith("ref_"):
        raw = command.args.removeprefix("ref_")
        if raw.isdigit():
            ref_id = int(raw)
    ensure_user(msg.from_user.id, ref_id)
    me = await bot.get_me()
    ref_url = f"{PROTO}{TG_HOST}/{me.username}?start=ref_{msg.from_user.id}"
    share_url = f"{PROTO}{TG_HOST}/share/url?url={quote(ref_url, safe='')}"
    name = msg.from_user.first_name or "do'st"
    text = (
        f"Xush kelibsiz, {name}!\n\n"
        "Rang Quti — ranglarni ajratish o'yini:\n"
        "• Har bir bosqich: +18 600 so'm\n"
        "• Har bir faol do'st: +20 000 so'm\n"
        "• Yechib olish: 400 000 so'm va 8 ta faol do'st\n\n"
        "Pastdagi tugmani bosing:"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="O'yinni boshlash",
                    web_app=WebAppInfo(url=WEBAPP_URL),
                )
            ],
            [
                InlineKeyboardButton(
                    text="Do'stlarni taklif qilish",
                    url=share_url,
                )
            ],
        ]
    )
    await msg.answer(text, reply_markup=kb)


@dp.chat_join_request()
async def on_join_request(ev: ChatJoinRequest) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO join_requests (user_id, chat_id) VALUES (?, ?)",
            (ev.from_user.id, ev.chat.id),
        )


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    await bot.delete_webhook(drop_pending_updates=True)
    task = asyncio.create_task(dp.start_polling(bot))
    yield
    task.cancel()
    await bot.session.close()


app = FastAPI(lifespan=lifespan)


class WinBody(BaseModel):
    level: int


class WdBody(BaseModel):
    card: str


@app.get("/")
async def index():
    return FileResponse("public/index.html")


@app.get("/api/state")
async def get_state(x_init_data: str = Header(...)):
    uid = verify_init_data(x_init_data)
    ensure_user(uid)
    sub = await is_user_subscribed(uid)
    if sub:
        activate_referral_if_needed(uid)
    me = await bot.get_me()
    with sqlite3.connect(DB_PATH) as conn:
        bal, lvl = conn.execute(
            "SELECT balance, level FROM users WHERE user_id = ?", (uid,)
        ).fetchone()
        tot, act = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(ref_active), 0) "
            "FROM users WHERE referrer_id = ?",
            (uid,),
        ).fetchone()
    return {
        "user_id": uid,
        "balance": bal,
        "level": lvl,
        "level_reward": LEVEL_REWARD,
        "min_withdraw": MIN_WITHDRAW,
        "min_withdraw_refs": MIN_WITHDRAW_REFS,
        "subscribed": sub,
        "channels": CHANNELS,
        "ref_link": f"{PROTO}{TG_HOST}/{me.username}?start=ref_{uid}",
        "ref_reward": REF_REWARD,
        "total_refs": tot,
        "active_refs": act,
        "inactive_refs": tot - act,
        "ref_earned": act * REF_REWARD,
    }


@app.post("/api/check-sub")
async def check_sub(x_init_data: str = Header(...)):
    return await get_state(x_init_data)


@app.post("/api/level-win")
async def level_win(body: WinBody, x_init_data: str = Header(...)):
    uid = verify_init_data(x_init_data)
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT level, balance FROM users WHERE user_id = ?", (uid,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Topilmadi")
        lvl, bal = row
        if body.level == lvl:
            lvl += 1
            bal += LEVEL_REWARD
            conn.execute(
                "UPDATE users SET level = ?, balance = ? WHERE user_id = ?",
                (lvl, bal, uid),
            )
    return {"level": lvl, "balance": bal}


@app.post("/api/withdraw")
async def withdraw(body: WdBody, x_init_data: str = Header(...)):
    uid = verify_init_data(x_init_data)
    card = "".join(ch for ch in body.card if ch.isdigit())
    if len(card) != 16:
        raise HTTPException(status_code=400, detail="16 xonali karta kiriting")
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT balance FROM users WHERE user_id = ?", (uid,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Topilmadi")
        (bal,) = row
        (act,) = conn.execute(
            "SELECT COALESCE(SUM(ref_active), 0) "
            "FROM users WHERE referrer_id = ?",
            (uid,),
        ).fetchone()
        if bal < MIN_WITHDRAW:
            raise HTTPException(status_code=400, detail="Limit: 400 000 so'm")
        if act < MIN_WITHDRAW_REFS:
            raise HTTPException(status_code=400, detail="Kamida 8 ta faol do'st")
        conn.execute(
            "INSERT INTO withdrawals (user_id, amount, card) VALUES (?, ?, ?)",
            (uid, bal, card),
        )
        conn.execute("UPDATE users SET balance = 0 WHERE user_id = ?", (uid,))
    return {"balance": 0, "amount": bal}
