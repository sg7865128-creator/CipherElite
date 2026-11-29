import asyncio

from telethon import events

from utils.utils import CipherElite
from plugins.bot import add_handler

VERSION = "1.0.0"
CATEGORY = "utilities"

# ====== Settings ======
# Public inline whisper bot (bina @ ke). Pehle manually test kar lena:
# kisi chat me  @WhisperStarkBot hello @username  likhke dekho.
WHISPER_BOT = "WhisperStarkBot"
# ======================


def init(client_instance):
    commands = [
        ".ww @username <message> - Secret whisper bhejo (sirf wahi padh sakta hai)",
        ".ww <message> - (Kisi ke message pe reply karke) usko whisper bhejo",
    ]
    description = (
        "🤫 **Easy Whisper**\n"
        "Public inline whisper bot se secret message bhejta hai. "
        "Apne assistant bot ya inline mode ki zaroorat nahi."
    )
    add_handler("easywhisper", commands, description)


async def flash(event, text, delay=6):
    """Status dikhata hai aur thodi der baad delete kar deta hai."""
    try:
        msg = await event.edit(text)
    except Exception:
        try:
            msg = await event.respond(text)
        except Exception:
            return
    await asyncio.sleep(delay)
    try:
        await msg.delete()
    except Exception:
        pass


@CipherElite.on(events.NewMessage(pattern=r"^\.ww(?: |$)(.*)", outgoing=True))
async def easy_whisper(event):
    args = event.pattern_match.group(1).strip()
    reply_to = event.reply_to_msg_id
    target = None
    secret_text = ""

    # 1. Target aur secret text nikalo
    try:
        if event.is_reply:
            reply_msg = await event.get_reply_message()
            target = await reply_msg.get_sender()
            secret_text = args
        else:
            parts = args.split(" ", 1)
            if len(parts) < 2:
                return await flash(
                    event,
                    "❌ Use: `.ww @username <message>` ya kisi ko reply karke `.ww <message>`",
                )
            target = await event.client.get_entity(parts[0])
            secret_text = parts[1].strip()
    except Exception:
        return await flash(event, "❌ User nahi mila. Username check karo.")

    if not target or not secret_text:
        return await flash(event, "❌ User aur message dono chahiye.")

    username = getattr(target, "username", None)
    target_ref = f"@{username}" if username else str(target.id)
    query = f"{secret_text} {target_ref}"

    # 2. Secret text turant delete (kisi ko dikhna nahi chahiye)
    try:
        await event.delete()
    except Exception:
        pass

    # 3. Whisper bot se inline result lo aur chat me bhej do
    try:
        results = await event.client.inline_query(WHISPER_BOT, query)
        if not results:
            return await flash(event, "❌ Whisper bot ne koi result nahi diya. Query format check karo.")
        await results[0].click(event.chat_id, reply_to=reply_to)
    except Exception as e:
        await flash(event, f"❌ Whisper error: `{e}`", delay=10)
