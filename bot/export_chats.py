import asyncio
import csv
import os
from telethon import TelegramClient
from telethon.types import Channel, Chat, User

TG_API_ID = int(os.environ["TG_API_ID"])
TG_API_HASH = os.environ["TG_API_HASH"]
SESSION_FILE = "memory/userbot_session.session"


async def main():
    client = TelegramClient(SESSION_FILE, TG_API_ID, TG_API_HASH)

    await client.start()
    print("Подключено. Получаю список диалогов...")

    rows = []

    async for dialog in client.iter_dialogs():
        entity = dialog.entity

        # Пропускаем личные чаты с обычными пользователями
        if isinstance(entity, User):
            continue

        title = getattr(entity, "title", None) or getattr(entity, "first_name", "") or ""
        chat_id = entity.id

        username = getattr(entity, "username", None)
        chat_type = "channel" if isinstance(entity, Channel) else "group"

        is_public = bool(username)

        public_link = ""
        if is_public:
            public_link = f"https://t.me/{username}"

        rows.append(
            {
                "title": title,
                "type": chat_type,
                "username": username or "",
                "public_link": public_link,
                "chat_id": str(chat_id),
            }
        )

    rows.sort(key=lambda r: (r["type"], r["title"].lower()))

    filename = "chats_export.csv"
    with open(filename, "w", newline="", encoding="utf-8") as f:
        fieldnames = ["title", "type", "username", "public_link", "chat_id"]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    print(f"Готово. Сохранено {len(rows)} чатов/каналов/групп в файл {filename}")
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
