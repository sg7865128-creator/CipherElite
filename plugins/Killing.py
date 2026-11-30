import asyncio
import json
import os
import random
import re
import time
from datetime import datetime, timedelta, timezone

from telethon import events
from telethon.errors import FloodWaitError, MessageIdInvalidError, ChatWriteForbiddenError
from telethon.tl.types import User
from telethon.utils import get_display_name

from plugins.bot import add_handler
from utils.utils import CipherElite
from utils.decorators import is_owner_or_sudo

VERSION = "1.1.0"
CATEGORY = "utilities"

active_hunts = set()
active_sugus = set()
my_cmd_ids = set()  # (chat_id, msg_id) - mere bheje /kill /bal /rob ke IDs

HUNT_HISTORY_FILE = 'hunt_history.json'
SUGU_HISTORY_FILE = 'sugu_history.json'

# Bot ek baar me is se zyada rob nahi karne deta, to isse zyada wale ko skip karke list me daalte hain
ROB_LIMIT = 10000

# Bot ke message me ye words aaye to hunt/sugu apne aap ruk jayega
VERIFY_WORDS = ("verify", "verification", "captcha")


def init(client_instance):
    commands = [
        "*hunt - Kill + Bal + Rob on active users",
        "*unhunt - Stop hunt",
        "*sugu - Bal + Rob on active users",
        "*gudu - Stop sugu",
    ]
    description = "Automated kill/bal/rob commands for group chats. Verify aate hi auto stop."
    add_handler("killbot", commands, description)


def load_history(filename):
    if os.path.exists(filename):
        try:
            with open(filename, 'r') as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_history(filename, history):
    try:
        with open(filename, 'w') as f:
            json.dump(history, f, indent=2)
    except Exception:
        pass


async def notify(event, text, delay):
    """Message edit karta hai (sudo ke message par edit nahi hota, to reply karta hai), delay ke baad delete."""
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


async def human_reply(chat_id, target_msg, text):
    """Insaan jaisi typing speed ke saath reply bhejta hai."""
    typing_duration = random.uniform(1.2, 2.2) + (len(text) * random.uniform(0.10, 0.18))
    async with CipherElite.action(chat_id, 'typing'):
        await asyncio.sleep(typing_duration)
    msg = await target_msg.reply(text)
    if len(my_cmd_ids) > 500:
        my_cmd_ids.clear()
    my_cmd_ids.add((chat_id, msg.id))
    return msg


async def get_user_coins(chat_id, bal_msg_id):
    """/bal ke reply se coins nikalta hai."""
    for _ in range(15):  # 7.5 seconds tak check karega
        await asyncio.sleep(0.5)
        async for msg in CipherElite.iter_messages(chat_id, min_id=bal_msg_id, limit=10):
            text = msg.raw_text or ""
            if "Coins:" in text and "$" in text:
                if msg.reply_to_msg_id == bal_msg_id or msg.sender_id != (await CipherElite.get_me()).id:
                    match = re.search(r'Coins:\s*\$([\d,]+)', text)
                    if match:
                        amount_str = match.group(1).replace(',', '')
                        return int(amount_str)
    return 0


async def collect_targets(chat_id, me_id, history, cooldown):
    """Pichle 3 din ke active real users ko collect karta hai."""
    three_days_ago = datetime.now(timezone.utc) - timedelta(days=3)
    targets = {}
    now_ts = time.time()

    async for msg in CipherElite.iter_messages(chat_id, limit=4000):
        if msg.date < three_days_ago:
            break
        if not msg.sender_id or msg.action:
            continue
        if msg.sender_id in targets or msg.sender_id == me_id:
            continue

        user_key = f"{chat_id}_{msg.sender_id}"
        if (now_ts - history.get(user_key, 0)) < cooldown:
            continue

        sender = msg.sender or await msg.get_sender()
        if isinstance(sender, User) and not sender.bot and not sender.deleted:
            targets[sender.id] = msg

    target_list = list(targets.values())
    random.shuffle(target_list)
    return target_list


def msg_link(chat, chat_id, msg_id):
    """Message ka seedha link (public group ya supergroup)."""
    username = getattr(chat, "username", None)
    if username:
        return f"https://t.me/{username}/{msg_id}"
    cid = str(chat_id)
    if cid.startswith("-100"):
        return f"https://t.me/c/{cid[4:]}/{msg_id}"
    return None


async def kill_succeeded(chat_id, kill_msg_id):
    """Bot ne mere /kill ko reply karke 'killed ... Earned' bola ya nahi."""
    try:
        async for msg in CipherElite.iter_messages(chat_id, min_id=kill_msg_id, limit=20):
            if msg.reply_to_msg_id == kill_msg_id:
                t = (msg.raw_text or "").lower()
                if "killed" in t and "earned" in t:
                    return True
    except Exception as e:
        print(f"[killbot] kill_succeeded error: {e}")
    return False


async def log_rich(rich, chat, chat_id, target_msg, coins, tag):
    """10k+ wale user ko Saved Messages me ek chalti hui list me daalta hai (ek hi message edit hota rehta hai)."""
    try:
        sender = target_msg.sender or await target_msg.get_sender()
        name = re.sub(r'[\[\]()*_`~]', '', get_display_name(sender) or "User")
        uname = f" @{sender.username}" if getattr(sender, "username", None) else ""
        link = msg_link(chat, chat_id, target_msg.id)

        line = f"• [{name}](tg://user?id={target_msg.sender_id}){uname} — ${coins:,}"
        if link:
            line += f" — [message]({link})"

        # 30 line ke baad naya message shuru
        if len(rich["lines"]) >= 30:
            rich["lines"] = []
            rich["msg"] = None
        rich["lines"].append(line)

        chat_title = re.sub(r'[\[\]()*_`~]', '', getattr(chat, "title", "") or "")
        text = f"💰 {tag} · {chat_title}\n10k+ wale (rob nahi kiya, tum karo):\n\n" + "\n".join(rich["lines"])

        if rich["msg"] is None:
            rich["msg"] = await CipherElite.send_message("me", text, link_preview=False)
        else:
            await rich["msg"].edit(text, link_preview=False)
    except Exception as e:
        print(f"[killbot] log_rich error: {e}")


async def register_commands():
    print("[killbot] register_commands called")

    # ==========================================
    # 0. VERIFY WATCHER (verify aate hi auto stop)
    # ==========================================
    @CipherElite.on(events.NewMessage(incoming=True))
    async def verify_watcher(event):
        if not (active_hunts or active_sugus):
            return

        text = (event.raw_text or "").lower()
        if not any(w in text for w in VERIFY_WORDS):
            return

        # Sirf bot ke message pe react karo
        sender = await event.get_sender()
        if not (isinstance(sender, User) and sender.bot):
            return

        print(f"[killbot] Verify-word message: chat={event.chat_id} reply_to={event.reply_to_msg_id}")

        # Group me: sirf tab jab bot ne MERE bheje command ko reply kiya ho.
        # ID se match karte hain, kyunki mera command pehle hi delete ho chuka hota hai.
        if not event.is_private:
            if (event.chat_id, event.reply_to_msg_id) not in my_cmd_ids:
                print("[killbot] Verify message mere command ka reply nahi tha, ignore")
                return

        active_hunts.clear()
        active_sugus.clear()
        print("[killbot] Verify aaya, hunt/sugu band kar diya")
        try:
            await CipherElite.send_message(
                "me", "⚠️ Verify message aaya, hunt/sugu ruk gaya. Bot ke DM me verify karo."
            )
        except Exception:
            pass

    # ==========================================
    # 1. *hunt COMMAND (Kill + Bal + Rob)
    # ==========================================
    @CipherElite.on(events.NewMessage(pattern=r'^\*hunt$'))
    async def hunt_handler(event):
        if not await is_owner_or_sudo(event):
            return

        if not event.is_group:
            await notify(event, "⚠️ Yeh command sirf Group Chats (GC) me kaam karti hai.", 3)
            return

        chat_id = event.chat_id
        if chat_id in active_hunts:
            await notify(event, "⚠️ Is GC me pehle se *hunt chal raha hai! Rokne ke liye *unhunt likhein.", 3)
            return

        active_hunts.add(chat_id)
        try:
            await event.delete()
        except Exception:
            pass

        me = await CipherElite.get_me()
        history = load_history(HUNT_HISTORY_FILE)
        cooldown = 24 * 3600
        rich = {"msg": None, "lines": []}
        try:
            chat = await event.get_chat()
        except Exception:
            chat = None

        try:
            target_list = await collect_targets(chat_id, me.id, history, cooldown)

            for target_msg in target_list:
                if chat_id not in active_hunts:
                    break
                try:
                    # Step 1: /kill
                    kill_msg = await human_reply(chat_id, target_msg, '/kill')
                    history[f"{chat_id}_{target_msg.sender_id}"] = time.time()

                    await asyncio.sleep(random.uniform(2.0, 3.0))

                    if chat_id not in active_hunts:
                        try:
                            await kill_msg.delete()
                        except Exception:
                            pass
                        break

                    # Step 2: /bal
                    await asyncio.sleep(random.uniform(1.0, 1.8))
                    bal_msg = await human_reply(chat_id, target_msg, '/bal')

                    # Pehle coins read karega, uske baad hi /bal delete hoga
                    coins = await get_user_coins(chat_id, bal_msg.id)

                    # Bot ka kill reply ab tak aa chuka hoga, check karke /kill delete karo
                    killed = await kill_succeeded(chat_id, kill_msg.id)
                    print(f"[HUNT] Detected Coins: {coins}, killed={killed}")

                    try:
                        await bal_msg.delete()
                    except Exception:
                        pass
                    try:
                        await kill_msg.delete()
                    except Exception:
                        pass

                    # Step 3: /rob <amount> (10k+ wale ko skip, Saved Messages me link)
                    if coins > ROB_LIMIT:
                        # Rob nahi karna. List me sirf wo jinko kill ho gaya (protected nahi)
                        if killed:
                            await log_rich(rich, chat, chat_id, target_msg, coins, "HUNT")
                    elif coins > 0 and chat_id in active_hunts:
                        await asyncio.sleep(random.uniform(0.8, 1.5))
                        rob_msg = await human_reply(chat_id, target_msg, f'/rob {min(coins, ROB_LIMIT)}')

                        await asyncio.sleep(random.uniform(2.0, 3.0))
                        try:
                            await rob_msg.delete()
                        except Exception:
                            pass

                    await asyncio.sleep(random.uniform(2.5, 4.5))

                except FloodWaitError as e:
                    await asyncio.sleep(e.seconds + 2)
                except MessageIdInvalidError:
                    continue
                except ChatWriteForbiddenError:
                    break
                except Exception as e:
                    print(f"Error: {e}")
                    continue
        finally:
            save_history(HUNT_HISTORY_FILE, history)
            active_hunts.discard(chat_id)

    @CipherElite.on(events.NewMessage(pattern=r'^\*unhunt$'))
    async def unhunt_handler(event):
        if not await is_owner_or_sudo(event):
            return

        chat_id = event.chat_id
        if chat_id in active_hunts:
            active_hunts.discard(chat_id)
            await notify(event, "🛑 Hunt rok di gayi hai.", 2)

    # ==========================================
    # 2. *sugu COMMAND (Sirf Bal + Rob)
    # ==========================================
    @CipherElite.on(events.NewMessage(pattern=r'^\*sugu$'))
    async def sugu_handler(event):
        if not await is_owner_or_sudo(event):
            return

        if not event.is_group:
            await notify(event, "⚠️ Yeh command sirf Group Chats (GC) me kaam karti hai.", 3)
            return

        chat_id = event.chat_id
        if chat_id in active_sugus:
            await notify(event, "⚠️ Is GC me pehle se *sugu chal raha hai! Rokne ke liye *gudu likhein.", 3)
            return

        active_sugus.add(chat_id)
        try:
            await event.delete()
        except Exception:
            pass

        me = await CipherElite.get_me()
        history = load_history(SUGU_HISTORY_FILE)
        cooldown = 24 * 3600
        rich = {"msg": None, "lines": []}
        try:
            chat = await event.get_chat()
        except Exception:
            chat = None

        try:
            target_list = await collect_targets(chat_id, me.id, history, cooldown)

            for target_msg in target_list:
                if chat_id not in active_sugus:
                    break
                try:
                    # Step 1: /bal
                    bal_msg = await human_reply(chat_id, target_msg, '/bal')
                    history[f"{chat_id}_{target_msg.sender_id}"] = time.time()

                    # Coins read hone tak wait karega
                    coins = await get_user_coins(chat_id, bal_msg.id)
                    print(f"[SUGU] Detected Coins: {coins}")

                    try:
                        await bal_msg.delete()
                    except Exception:
                        pass

                    # Step 2: /rob <amount> (10k+ wale ko skip, Saved Messages me link)
                    if coins > ROB_LIMIT:
                        print(f"[SUGU] {coins} coins (10k+), rob skip")
                    elif coins > 0 and chat_id in active_sugus:
                        await asyncio.sleep(random.uniform(0.8, 1.5))
                        rob_msg = await human_reply(chat_id, target_msg, f'/rob {min(coins, ROB_LIMIT)}')

                        await asyncio.sleep(random.uniform(2.0, 3.0))
                        try:
                            await rob_msg.delete()
                        except Exception:
                            pass

                    await asyncio.sleep(random.uniform(2.5, 4.5))

                except FloodWaitError as e:
                    await asyncio.sleep(e.seconds + 2)
                except MessageIdInvalidError:
                    continue
                except ChatWriteForbiddenError:
                    break
                except Exception as e:
                    print(f"Error: {e}")
                    continue
        finally:
            save_history(SUGU_HISTORY_FILE, history)
            active_sugus.discard(chat_id)

    @CipherElite.on(events.NewMessage(pattern=r'^\*gudu$'))
    async def gudu_handler(event):
        if not await is_owner_or_sudo(event):
            return

        chat_id = event.chat_id
        if chat_id in active_sugus:
            active_sugus.discard(chat_id)
            await notify(event, "🛑 Sugu (Bal + Rob) rok diya gaya hai.", 2)
