import asyncio
import json
import os
import re
import time

from telethon import events
from telethon.errors import FloodWaitError

from plugins.bot import add_handler
from utils.utils import CipherElite
from utils.decorators import is_owner_or_sudo

VERSION = "1.1.0"
CATEGORY = "utilities"

STATE_FILE = "autoprotect.json"

# ====== Game bot ke hisaab se settings ======
PROTECT_CMD = "/protect 1d"  # 1 din ka protection, 500 coins lagte hain
PROTECT_SECONDS = 24 * 3600
BUFFER = 0  # expiry ke itne second baad protect bhejega (0 = turant)
NO_COINS_RETRY = 600  # coins kam hone par itne second baad dobara try
# Coins kam hone ka reply:
#   "You need $400 to protect but you have only $200."
NO_COINS_WORDS = ("you need $", "have only", "not enough", "insufficient", "afford")
# Bot ke known replies:
#   "You are now protected for 1d."
#   "You are already protected. Remaining: 0d 5h 57m 38s"
REMAINING_RE = re.compile(
    r"remaining:\s*(?:(\d+)d)?\s*(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?"
)
# ============================================

_task = None


def init(client_instance):
    commands = [
        "*autoprot on [@bot] [hours_left] - Bot ke DM me auto protect chalu (@bot na likho to current DM use hoga)",
        "*autoprot off - Auto protect band",
        "*autoprot status - Status dekho",
    ]
    description = "Protection khatam hote hi automatically dobara protect leta hai."
    add_handler("autoprotect", commands, description)


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_state(state):
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, indent=2)
    except Exception:
        pass


async def notify(event, text, delay=5):
    msg = event
    try:
        await event.edit(text)
    except Exception:
        try:
            msg = await event.reply(text)
        except Exception:
            return
    await asyncio.sleep(delay)
    try:
        await msg.delete()
    except Exception:
        pass


def classify(text):
    """Bot ke message ko pehchanta hai. AI chat wale messages ignore ho jate hain.
    Returns (status, remaining_seconds). status: ok / already / no_coins / None"""
    t = text.lower()
    if "already protected" in t:
        m = REMAINING_RE.search(t)
        if m and any(m.groups()):
            d, h, mi, s = (int(x or 0) for x in m.groups())
            return "already", d * 86400 + h * 3600 + mi * 60 + s
        return "already", None
    if "now protected" in t:
        return "ok", None
    if any(w in t for w in NO_COINS_WORDS):
        return "no_coins", None
    return None, None


async def protect_once(chat_id):
    """/protect 1d bhejta hai aur bot ka reply pehchanta hai."""
    sent_at = time.time()
    sent = await CipherElite.send_message(chat_id, PROTECT_CMD)

    status, remaining = "fail", None
    for _ in range(16):  # 8 seconds tak wait
        await asyncio.sleep(0.5)
        found = False
        async for m in CipherElite.iter_messages(chat_id, min_id=sent.id, limit=10):
            if m.out:
                continue
            s, r = classify(m.raw_text or "")
            if s:
                status, remaining = s, r
                found = True
                break
        if found:
            break

    try:
        await sent.delete()
    except Exception:
        pass

    return status, remaining, sent_at


async def protect_loop():
    fails = 0
    while True:
        state = load_state()
        if not state.get("enabled") or not state.get("chat_id"):
            await asyncio.sleep(30)
            continue

        due = state.get("last_protected", 0) + PROTECT_SECONDS + BUFFER
        wait = due - time.time()
        if wait > 0:
            await asyncio.sleep(min(wait, 30))
            continue

        try:
            status, remaining, sent_at = await protect_once(state["chat_id"])
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds + 2)
            continue
        except Exception as e:
            print(f"[autoprotect] Error: {e}")
            status, remaining, sent_at = "fail", None, time.time()

        if status == "ok":
            state["last_protected"] = sent_at
            save_state(state)
            fails = 0
            print("[autoprotect] Protected successfully")
        elif status == "already" and remaining is not None:
            # Bot ne bacha hua time bataya, timer usse sync kar lo
            state["last_protected"] = time.time() + remaining - PROTECT_SECONDS
            save_state(state)
            fails = 0
            print(f"[autoprotect] Already protected, synced ({remaining}s bacha)")
        elif status == "no_coins":
            print("[autoprotect] Coins kam hain (500 chahiye), baad me try karunga")
            await asyncio.sleep(NO_COINS_RETRY)
        else:
            fails += 1
            print(f"[autoprotect] Protect fail #{fails}")
            await asyncio.sleep(2 if fails < 10 else 60)


def ensure_task():
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(protect_loop())


def fmt_left(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


async def register_commands():
    print("[autoprotect] register_commands called")
    ensure_task()

    @CipherElite.on(events.NewMessage(pattern=r'^\*autoprot(?:\s+(on|off|status))?(?:\s+(@\w+))?(?:\s+([\d.]+))?$'))
    async def autoprot_handler(event):
        if not await is_owner_or_sudo(event):
            return

        action = event.pattern_match.group(1) or "status"
        username = event.pattern_match.group(2)
        hours_left = event.pattern_match.group(3)
        state = load_state()

        if action == "on":
            # Target: @username diya ho to wahi, warna current DM
            if username:
                try:
                    bot_entity = await CipherElite.get_entity(username)
                    target_id = bot_entity.id
                except Exception:
                    await notify(event, "⚠️ Bot nahi mila. Username check karo.")
                    return
            elif event.is_private:
                target_id = event.chat_id
            else:
                await notify(event, "⚠️ Bot ke DM me chalao, ya likho: *autoprot on @botusername")
                return

            state["enabled"] = True
            state["chat_id"] = target_id
            if hours_left:
                left = min(float(hours_left) * 3600, PROTECT_SECONDS)
                state["last_protected"] = time.time() - (PROTECT_SECONDS - left)
                msg = f"✅ Auto protect ON. Agla protect ~{fmt_left(left)} baad."
            else:
                state["last_protected"] = 0
                msg = "✅ Auto protect ON. Abhi bot se protect/time check kar raha hoon."
            save_state(state)
            ensure_task()
            await notify(event, msg)

        elif action == "off":
            state["enabled"] = False
            save_state(state)
            await notify(event, "🛑 Auto protect band kar diya.")

        else:
            if not state.get("enabled"):
                await notify(event, "ℹ️ Auto protect OFF hai.")
            else:
                left = state.get("last_protected", 0) + PROTECT_SECONDS - time.time()
                await notify(event, f"ℹ️ Auto protect ON. Protection bacha: {fmt_left(left)}")
