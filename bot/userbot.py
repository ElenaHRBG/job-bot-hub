import os
from pathlib import Path
from telethon import TelegramClient

SESSION_PATH = Path("/app/memory/userbot_session")


def get_userbot_client() -> TelegramClient:
    api_id = int(os.environ["TG_API_ID"])
    api_hash = os.environ["TG_API_HASH"]
    return TelegramClient(str(SESSION_PATH), api_id, api_hash)
