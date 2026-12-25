from datetime import time as dtime
from zoneinfo import ZoneInfo
import os, sys, logging
from telegram.ext import Application, CommandHandler, MessageHandler, filters

sys.path.insert(0, "/app")

from memory.knowledge_base import init_db
from bot.userbot import get_userbot_client
from bot.job_hunter import (
    job_hunter_job, check_channels_job, resolve_channel, channel_label, ALL_CHANNELS,
)

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger(__name__)


async def post_init(application: Application) -> None:
    init_db()

    owner_chat_id = int(os.environ["OWNER_CHAT_ID"])
    application.bot_data["owner_chat_id"] = owner_chat_id

    userbot = get_userbot_client()
    await userbot.start()
    application.bot_data["userbot"] = userbot

    log.info("Userbot connected.")

    application.job_queue.run_daily(
        job_hunter_job, time=dtime(11, 0, tzinfo=ZoneInfo("Europe/Sofia")), name="job_hunter_11"
    )
    application.job_queue.run_daily(
        job_hunter_job, time=dtime(19, 0, tzinfo=ZoneInfo("Europe/Sofia")), name="job_hunter_19"
    )
    application.job_queue.run_once(check_channels_job, when=60)

    await application.bot.send_message(
        owner_chat_id, "Бот запущен и следит за вакансиями."
    )


async def cmd_setresume(update, context):
    doc = update.message.document
    if not doc or "pdf" not in (doc.mime_type or "").lower():
        await update.message.reply_text("Приложите PDF-файл.")
        return
    tg_file = await context.bot.get_file(doc.file_id)
    await tg_file.download_to_drive("/app/memory/resume.pdf")
    await update.message.reply_text("Резюме сохранено.")


async def cmd_runjobs(update, context):
    await update.message.reply_text("Запускаю поиск вакансий…")

    owner_chat_id = context.bot_data.get("owner_chat_id")
    userbot = context.bot_data.get("userbot")

    if not owner_chat_id:
        await update.message.reply_text("Ошибка: owner_chat_id ещё не установлен.")
        return

    if not userbot:
        await update.message.reply_text(
            "Ошибка: Telegram userbot не подключён. "
            "Сначала выполните вход userbot'а."
        )
        return

    await job_hunter_job(context, force=True)
    await update.message.reply_text("Поиск завершён. Проверьте найденные вакансии выше.")


async def cmd_find(update, context):
    from bot.search import parse_find_args, run_find

    owner_chat_id = context.bot_data.get("owner_chat_id")
    if not update.effective_user or update.effective_user.id != owner_chat_id:
        return  # команда только для владельца, остальных молча игнорируем

    userbot = context.bot_data.get("userbot")
    if not userbot:
        await update.message.reply_text("Юзербот не подключён.")
        return

    query, days = parse_find_args(context.args or [])
    if not query:
        await update.message.reply_text(
            "Использование: /find слово или фраза [дней]\n"
            "Например: /find HR Business Partner 14 (по умолчанию 30 дней)"
        )
        return

    await update.message.reply_text(f"Ищу «{query}» за {days} дн. по всем чатам…")
    try:
        r = await run_find(userbot, query, days)
    except Exception as exc:
        log.exception("find failed")
        await update.message.reply_text(f"Поиск не удался: {exc}")
        return

    lines = [
        f"Найдено: {r['found']}",
        f"Переслано в «Поиск»: {r['forwarded']}",
    ]
    if r["link_only"]:
        lines.append(f"Только ссылкой (пересылка запрещена): {r['link_only']}")
    lines += [
        f"Пропущено как дубли: {r['dups']}",
        f"Папка: {r['folder']}",
        f"Канал «Поиск»: {r['channel_link']}",
    ]
    await update.message.reply_text("\n".join(lines), disable_web_page_preview=True)


async def cmd_stats(update, context):
    import asyncio, csv, io
    from telethon.errors import FloodWaitError
    from telethon.tl.functions.channels import GetFullChannelRequest

    userbot = context.bot_data.get("userbot")
    if not userbot:
        await update.message.reply_text("Юзербот не подключён.")
        return

    await update.message.reply_text(
        f"Считаю участников по {len(ALL_CHANNELS)} каналам, это займёт несколько минут…"
    )

    rows = []
    for channel in ALL_CHANNELS:
        username, title, count = str(channel), "", ""
        try:
            entity = await resolve_channel(userbot, channel)
            username = channel_label(channel, entity)
            title = getattr(entity, "title", "") or ""
            full = await userbot(GetFullChannelRequest(entity))
            count = full.full_chat.participants_count or ""
        except FloodWaitError as e:
            log.warning("FloodWait %ss on %s", e.seconds, username)
            await asyncio.sleep(e.seconds + 1)
        except Exception as e:
            log.warning("stats: %s failed: %s", username, e)
        rows.append((username, title, count))
        await asyncio.sleep(1.5)

    rows.sort(key=lambda r: (r[2] == "", -r[2] if r[2] != "" else 0))

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["username", "title", "participants"])
    writer.writerows(rows)
    data = io.BytesIO(buf.getvalue().encode("utf-8-sig"))

    await update.message.reply_document(
        document=data,
        filename="channels_stats.csv",
        caption=f"Готово: {sum(1 for r in rows if r[2] != '')} из {len(rows)} каналов с числом участников.",
    )


_allstats_running = False
_allstats_cancel = False


async def _flood_safe(make_call, what, attempts=5):
    """Вызывает make_call(); при FloodWait ждёт сколько велит Telegram и повторяет."""
    import asyncio
    from telethon.errors import FloodWaitError

    for _ in range(attempts):
        try:
            return await make_call()
        except FloodWaitError as err:
            log.warning("allstats: FloodWait %ss on %s, жду и продолжаю", err.seconds, what)
            await asyncio.sleep(err.seconds + 2)
    raise RuntimeError(f"FloodWait retries exhausted on {what}")


async def _channel_activity(userbot, entity, days=30):
    import asyncio
    from datetime import datetime, timezone, timedelta

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    async def collect():
        posts, views, last_post = 0, [], None
        async for msg in userbot.iter_messages(entity, limit=200):
            if last_post is None:
                last_post = msg.date
            if msg.date < cutoff:
                break
            posts += 1
            if msg.views is not None:
                views.append(msg.views)
        return posts, views, last_post

    try:
        posts, views, last_post = await _flood_safe(collect, f"messages {entity.id}")
    except Exception as err:
        log.warning("allstats: activity failed: %s", err)
        return {}
    finally:
        await asyncio.sleep(1.5)
    return {
        "posts": posts,
        "last_post": last_post.date().isoformat() if last_post else "",
        "avg_views": round(sum(views) / len(views)) if views else "",
    }


async def _dialog_folders(userbot):
    """Список папок Telegram: [(название, filter_obj)]."""
    from telethon.tl.functions.messages import GetDialogFiltersRequest

    try:
        res = await _flood_safe(lambda: userbot(GetDialogFiltersRequest()), "dialog filters")
    except Exception as err:
        log.warning("allstats: folders failed: %s", err)
        return []
    filters_ = getattr(res, "filters", res) or []
    out = []
    for f in filters_:
        if not hasattr(f, "include_peers"):  # DialogFilterDefault («Все чаты»)
            continue
        title = getattr(f, "title", "")
        title = getattr(title, "text", title) or ""
        out.append((title, f))
    return out


def _peer_ids(peers):
    from telethon import utils
    ids = set()
    for p in peers or []:
        try:
            ids.add(utils.get_peer_id(p, add_mark=False))
        except Exception:
            pass
    return ids


def _folders_for(dialog, folders):
    from datetime import datetime, timezone

    e = dialog.entity
    is_broadcast = bool(getattr(e, "broadcast", False))
    names = []
    for title, f in folders:
        included = _peer_ids(f.include_peers) | _peer_ids(f.pinned_peers)
        if e.id in included:
            names.append(title)
            continue
        if e.id in _peer_ids(getattr(f, "exclude_peers", None)):
            continue
        by_type = (is_broadcast and getattr(f, "broadcasts", False)) or (
            not is_broadcast and getattr(f, "groups", False))
        if not by_type:
            continue
        if getattr(f, "exclude_archived", False) and dialog.archived:
            continue
        if getattr(f, "exclude_read", False) and not dialog.unread_count:
            continue
        if getattr(f, "exclude_muted", False):
            ns = getattr(dialog.dialog, "notify_settings", None)
            mute = getattr(ns, "mute_until", None)
            if mute and mute > datetime.now(timezone.utc):
                continue
        names.append(title)
    return "; ".join(names)


async def cmd_allstats(update, context):
    global _allstats_running, _allstats_cancel
    import asyncio, csv, io
    from telethon.tl.functions.channels import GetFullChannelRequest
    from telethon.tl.types import Channel, Chat
    from bot.job_hunter import EXCLUDED_CHANNEL_IDS

    userbot = context.bot_data.get("userbot")
    if not userbot:
        await update.message.reply_text("Юзербот не подключён.")
        return
    if _allstats_running:
        await update.message.reply_text("Подсчёт уже идёт. Чтобы остановить, отправьте /cancel.")
        return

    _allstats_running = True
    _allstats_cancel = False
    try:
        await update.message.reply_text(
            "Собираю все ваши каналы и группы со статистикой. Это займёт 15–25 минут. Остановить: /cancel."
        )
        dialogs = await _flood_safe(lambda: userbot.get_dialogs(), "get_dialogs")
        # только каналы и группы: без личных чатов, ботов и мигрировавших старых групп
        channels = [
            d for d in dialogs
            if isinstance(d.entity, Channel)
            or (isinstance(d.entity, Chat) and not getattr(d.entity, "migrated_to", None)
                and not getattr(d.entity, "deactivated", False))
        ]
        folders = await _dialog_folders(userbot)

        bot_ids = {c for c in ALL_CHANNELS if isinstance(c, int)}
        bot_usernames = {c.lower() for c in ALL_CHANNELS if isinstance(c, str)}

        await update.message.reply_text(
            f"Найдено каналов и групп: {len(channels)}, папок: {len(folders)}"
        )

        rows = []
        for i, d in enumerate(channels, start=1):
            if _allstats_cancel:
                await update.message.reply_text("Остановлено. Отправляю то, что успел собрать.")
                break
            e = d.entity
            username = getattr(e, "username", None) or ""
            all_usernames = {username.lower()} if username else set()
            all_usernames |= {u.username.lower() for u in (getattr(e, "usernames", None) or [])}

            count = getattr(e, "participants_count", None)
            if not count and isinstance(e, Channel):
                try:
                    full = await _flood_safe(
                        lambda: userbot(GetFullChannelRequest(e)), f"full {d.name}")
                    count = full.full_chat.participants_count
                except Exception as err:
                    log.warning("allstats: %s failed: %s", d.name, err)
                    count = None
                await asyncio.sleep(1.5)
            act = await _channel_activity(userbot, e)

            in_bot = (e.id in bot_ids or bool(all_usernames & bot_usernames)) \
                and e.id not in EXCLUDED_CHANNEL_IDS
            rows.append((
                d.name or "",
                username,
                f"https://t.me/{username}" if username else "",
                "канал" if getattr(e, "broadcast", False) else "группа",
                count if count else "",
                act.get("posts", ""),
                act.get("last_post", ""),
                act.get("avg_views", ""),
                "да" if in_bot else "нет",
                _folders_for(d, folders),
            ))
            if i % 50 == 0:
                await update.message.reply_text(f"Обработано {i} из {len(channels)}")

        rows.sort(key=lambda r: (r[4] == "", -r[4] if r[4] != "" else 0))

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["название", "username", "ссылка", "тип", "подписчиков",
                         "постов за 30 дней", "последний пост", "средние просмотры",
                         "в боте сейчас", "папка"])
        writer.writerows(rows)
        data = io.BytesIO(buf.getvalue().encode("utf-8-sig"))

        in_bot_n = sum(1 for r in rows if r[8] == "да")
        log.info("allstats: done, rows=%d, in_bot=%d", len(rows), in_bot_n)
        await update.message.reply_document(
            document=data,
            filename="allstats.csv",
            caption=f"Готово: {len(rows)} каналов и групп, из них в боте сейчас: {in_bot_n}.",
        )
    except Exception as err:
        log.exception("allstats failed")
        await update.message.reply_text(f"Ошибка выгрузки: {err}")
    finally:
        _allstats_running = False


async def cmd_cancel(update, context):
    global _allstats_cancel
    _allstats_cancel = True
    await update.message.reply_text("Остановлю после текущего канала.")


def main() -> None:
    token = os.environ["BOT_TOKEN"]
    application = (
        Application.builder()
        .token(token)
        .post_init(post_init)
        .build()
    )

    application.add_handler(
        MessageHandler(filters.Document.PDF & ~filters.COMMAND, cmd_setresume)
    )
    application.add_handler(CommandHandler("runjobs", cmd_runjobs))
    application.add_handler(CommandHandler("stats", cmd_stats, block=False))
    application.add_handler(CommandHandler("allstats", cmd_allstats, block=False))
    application.add_handler(CommandHandler("cancel", cmd_cancel, block=False))
    application.add_handler(CommandHandler("find", cmd_find, block=False))

    from bot.job_hunter import handle_job_callback
    from telegram.ext import CallbackQueryHandler
    application.add_handler(CallbackQueryHandler(handle_job_callback))
    application.run_polling()


if __name__ == "__main__":
    main()
