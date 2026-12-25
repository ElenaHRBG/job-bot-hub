import asyncio, logging
from datetime import datetime, timezone, timedelta

log = logging.getLogger(__name__)

SEARCH_TITLE = "Поиск"
SEARCH_LIMIT = 50
PAGE_SIZE = 25
PAGE_PAUSE_SEC = 2
MAX_PAGES = 20
FORWARD_PAUSE_SEC = 1.5
DEFAULT_DAYS = 30

_find_lock = asyncio.Lock()


def parse_find_args(args: list[str]) -> tuple[str, int]:
    """'/find HR Business Partner 14' -> ('HR Business Partner', 14)."""
    days = DEFAULT_DAYS
    if len(args) > 1 and args[-1].isdigit():
        days = max(1, min(int(args[-1]), 365))
        args = args[:-1]
    return " ".join(args).strip(), days


async def _call(userbot, request):
    """Вызов API с ожиданием FloodWait (ждём указанное время и повторяем)."""
    from telethon.errors import FloodWaitError
    while True:
        try:
            return await userbot(request)
        except FloodWaitError as err:
            log.warning("find: FloodWait %ss on %s", err.seconds, type(request).__name__)
            await asyncio.sleep(err.seconds + 1)


async def get_search_channel(userbot):
    """Приватный канал «Поиск»: id хранится в SQLite (bot_settings),
    если канала нет — создаём от аккаунта userbot'а без публичной ссылки."""
    from telethon.tl.functions.channels import CreateChannelRequest
    from telethon.tl.types import PeerChannel
    from memory.knowledge_base import get_setting, set_setting

    saved = get_setting("search_channel_id")
    if saved:
        for attempt in range(2):
            try:
                entity = await userbot.get_entity(PeerChannel(int(saved)))
                if not getattr(entity, "left", False):
                    return entity
                break
            except ValueError:
                if attempt == 0:
                    await userbot.get_dialogs()  # подтянуть access_hash в кэш
            except Exception as exc:
                log.warning("find: saved search channel %s unavailable: %s", saved, exc)
                break

    result = await _call(userbot, CreateChannelRequest(
        title=SEARCH_TITLE, about="Результаты команды /find", broadcast=True,
    ))
    entity = result.chats[0]
    set_setting("search_channel_id", str(entity.id))
    log.info("find: created search channel id=%s", entity.id)
    return entity


async def ensure_search_folder(userbot, entity) -> str:
    """Добавляет канал в папку чатов «Поиск» (создаёт папку при отсутствии).
    Возвращает статус для итогового сообщения."""
    from telethon.tl.functions.messages import (
        GetDialogFiltersRequest, UpdateDialogFilterRequest,
    )
    from telethon.tl.types import DialogFilter
    from telethon import utils

    try:
        input_peer = utils.get_input_peer(entity)
        result = await _call(userbot, GetDialogFiltersRequest())
        filters = getattr(result, "filters", result)

        folder = None
        for f in filters:
            t = getattr(f, "title", None)
            if isinstance(f, DialogFilter) and (getattr(t, "text", t) == SEARCH_TITLE):
                folder = f
                break

        if folder is None:
            used = {f.id for f in filters if hasattr(f, "id")}
            folder = DialogFilter(
                id=next(i for i in range(2, 255) if i not in used),
                title=SEARCH_TITLE,
                pinned_peers=[], include_peers=[input_peer], exclude_peers=[],
            )
        elif all(utils.get_peer_id(p) != utils.get_peer_id(input_peer)
                 for p in folder.include_peers):
            folder.include_peers = list(folder.include_peers) + [input_peer]
        else:
            return "канал уже в папке «Поиск»"

        await _call(userbot, UpdateDialogFilterRequest(id=folder.id, filter=folder))
        return "канал в папке «Поиск»"
    except Exception as exc:
        log.warning("find: folder update failed: %s", exc)
        return f"папку «Поиск» создать не удалось ({exc}), канал есть в общем списке чатов"


def _message_link(chat, msg_id: int) -> str | None:
    from telethon.tl.types import Channel
    if isinstance(chat, Channel):
        if getattr(chat, "username", None):
            return f"https://t.me/{chat.username}/{msg_id}"
        return f"https://t.me/c/{chat.id}/{msg_id}"
    return None  # обычная группа — публичной ссылки на сообщение нет


async def _search_global(userbot, query: str, days: int, exclude_chat_id: int) -> list:
    """messages.SearchGlobal по всем диалогам за `days` дней, не более
    SEARCH_LIMIT результатов, страницы с паузой. Возвращает [(msg, chat)]."""
    from telethon.tl.functions.messages import SearchGlobalRequest
    from telethon.tl.types import (
        InputMessagesFilterEmpty, InputPeerEmpty, PeerUser, messages,
    )
    from telethon import utils

    min_date = datetime.now(timezone.utc) - timedelta(days=days)
    found = []
    offset_rate, offset_peer, offset_id = 0, InputPeerEmpty(), 0

    for page in range(MAX_PAGES):
        if len(found) >= SEARCH_LIMIT:
            break
        r = await _call(userbot, SearchGlobalRequest(
            q=query, filter=InputMessagesFilterEmpty(),
            min_date=min_date, max_date=None,
            offset_rate=offset_rate, offset_peer=offset_peer, offset_id=offset_id,
            limit=PAGE_SIZE,
        ))
        if not r.messages:
            break
        chats = {c.id: c for c in r.chats}
        for msg in r.messages:
            # личные переписки не пересылаем, только каналы и группы
            if isinstance(msg.peer_id, PeerUser):
                continue
            chat = chats.get(utils.get_peer_id(msg.peer_id, add_mark=False))
            # результаты из самого «Поиск» не считаем — иначе они съедают лимит
            if chat is not None and chat.id != exclude_chat_id:
                found.append((msg, chat))

        last = r.messages[-1]
        peers = {**{u.id: u for u in r.users}, **chats}
        last_chat = peers.get(utils.get_peer_id(last.peer_id, add_mark=False))
        if not isinstance(r, messages.MessagesSlice) or last_chat is None:
            break
        offset_rate = getattr(r, "next_rate", None) or int(last.date.timestamp())
        offset_peer = utils.get_input_peer(last_chat)
        offset_id = last.id
        await asyncio.sleep(PAGE_PAUSE_SEC)

    return found[:SEARCH_LIMIT]


async def run_find(userbot, query: str, days: int) -> dict:
    from telethon.errors import ChatForwardsRestrictedError
    from memory.knowledge_base import is_search_forwarded, mark_search_forwarded

    async with _find_lock:
        channel = await get_search_channel(userbot)
        folder_status = await ensure_search_folder(userbot, channel)
        results = await _search_global(userbot, query, days, channel.id)

        forwarded = dups = link_only = 0
        last_id = None
        for msg, chat in results:
            if is_search_forwarded(chat.id, msg.id):
                dups += 1
                continue

            link = _message_link(chat, msg.id)
            title = getattr(chat, "title", "") or ""
            caption = f"Источник: {title}\n{link or 'обычная группа, ссылки на сообщение нет'}"
            try:
                fwd = await userbot.forward_messages(channel, msg.id, from_peer=chat)
                sent = await userbot.send_message(
                    channel, caption, reply_to=fwd.id, link_preview=False,
                )
                forwarded += 1
            except ChatForwardsRestrictedError:
                # в источнике запрещена пересылка — оставляем только ссылку
                sent = await userbot.send_message(
                    channel, f"(пересылка запрещена источником)\n{caption}",
                    link_preview=False,
                )
                link_only += 1
            except Exception as exc:
                from telethon.errors import FloodWaitError
                if isinstance(exc, FloodWaitError):
                    log.warning("find: FloodWait %ss on forward", exc.seconds)
                    await asyncio.sleep(exc.seconds + 1)
                else:
                    log.warning("find: forward %s/%s failed: %s", chat.id, msg.id, exc)
                continue
            last_id = sent.id
            mark_search_forwarded(chat.id, msg.id, query)
            await asyncio.sleep(FORWARD_PAUSE_SEC)

        log.info(
            "find %r %dd: found=%d forwarded=%d link_only=%d dups=%d",
            query, days, len(results), forwarded, link_only, dups,
        )
        return {
            "found": len(results), "forwarded": forwarded, "link_only": link_only,
            "dups": dups, "folder": folder_status,
            "channel_link": f"https://t.me/c/{channel.id}/{last_id or 1}",
        }
