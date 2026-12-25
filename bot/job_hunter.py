import asyncio, hashlib, html as html_module, json
import logging, os, re, uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

log = logging.getLogger(__name__)

RESUME_PATH   = Path("/app/memory/resume.pdf")
CONFIG_DIR    = Path(os.environ.get("CONFIG_DIR", "/app/config"))
SALARY_MIN_EUR = int(os.environ.get("SALARY_MIN_EUR", "3000"))
SALARY_MIN_USD = int(os.environ.get("SALARY_MIN_USD", "3300"))
SALARY_MIN_RUB = int(os.environ.get("SALARY_MIN_RUB", "300000"))


def _config_path(name: str) -> Path:
    """config/<name>.txt, если есть, иначе config/<name>.example.txt."""
    real = CONFIG_DIR / f"{name}.txt"
    return real if real.exists() else CONFIG_DIR / f"{name}.example.txt"


def _load_list(name: str) -> list[str]:
    path = _config_path(name)
    if not path.exists():
        return []
    lines = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            lines.append(line)
    return lines


CANDIDATE_PROFILE = _config_path("candidate_profile").read_text(encoding="utf-8") \
    if _config_path("candidate_profile").exists() else ""

# Ключевые слова вакансий задаются в config/vacancy_keywords.txt
# (см. vacancy_keywords.example.txt - формат и пример).
VACANCY_KEYWORDS = _load_list("vacancy_keywords")

# Маркеры задаются в config/resume_markers.txt и
# config/not_vacancy_markers.txt (см. *.example.txt — формат и пример).
RESUME_MARKERS = _load_list("resume_markers")
NOT_VACANCY_MARKERS = _load_list("not_vacancy_markers")
REMOTE_MARKERS = [
    "remote", "remotely", "fully remote", "full remote", "remote-first",
    "remote work", "work from home", "wfh",
    "удалённо", "удаленно", "удалёнка", "удаленка", "дистанционно",
    "удалённая работа", "удаленная работа", "из дома",
]
HYBRID_MARKERS = ["гибрид", "гибридный", "гибридная", "hybrid"]
OFFICE_MARKERS = [
    "офис", "офисный", "офисная", "в офисе", "из офиса",
    "office", "on-site", "onsite", "on site",
]

SENIOR_TITLE_MARKERS = [
    "head", "director", "chief", "people lead", "vp",
    "директор", "руководитель",
]

LOCATION_MARKERS = [
    "москва", "moscow", "санкт-петербург", "спб", "saint petersburg",
    "кипр", "cyprus", "лимасол", "limassol", "никосия",
    "дубай", "dubai", "уае", "uae", "оаэ",
    "тбилиси", "tbilisi", "грузия", "georgia",
    "белград", "belgrade", "сербия", "serbia",
    "варшава", "warsaw", "польша", "poland", "краков",
    "берлин", "berlin", "германия", "germany", "мюнхен",
    "лондон", "london", "великобритания", "uk", "united kingdom",
    "испания", "spain", "барселона", "мадрид", "madrid", "barcelona",
    "болгария", "bulgaria", "софия", "sofia", "бургас", "burgas",
    "армения", "armenia", "ереван", "yerevan",
    "казахстан", "kazakhstan", "алматы", "almaty",
    "португалия", "portugal", "лиссабон", "lisbon",
    "нидерланды", "netherlands", "амстердам", "amsterdam",
    "сша", "usa", "united states", "нью-йорк", "new york",
    "черногория", "montenegro", "подгорица",
]

# Список публичных каналов и приватных каналов/групп (по числовому id,
# t.me/c/ID — резолвятся через PeerChannel, аккаунт уже должен в них
# состоять) задаётся в config/channels.txt и config/private_channels.txt
# (см. *.example.txt — формат и пример).
CHANNELS_TO_MONITOR = _load_list("channels")
PRIVATE_CHANNEL_IDS = [int(x) for x in _load_list("private_channels")]

# Каналы/группы, которые не мониторить, даже если попадут в список выше —
# config/excluded_channels.txt (см. excluded_channels.example.txt).
EXCLUDED_CHANNEL_IDS = {int(x) for x in _load_list("excluded_channels")}

ALL_CHANNELS = CHANNELS_TO_MONITOR + PRIVATE_CHANNEL_IDS
RESOLVE_PAUSE_SEC = 1.5


def _has_keywords(text: str) -> bool:
    """Ключевое слово должно быть в первых 500 символах — отсекает
    посты-сборники, где HR-вакансия просто затесалась где-то в середине
    длинного дайджеста разных вакансий."""
    head = text[:500].lower()
    return any(kw in head for kw in VACANCY_KEYWORDS)


def _looks_like_resume(text: str) -> bool:
    t = text.lower()
    return any(marker in t for marker in RESUME_MARKERS)
def _is_not_vacancy(text: str) -> bool:
    t = text.lower()
    return any(marker in t for marker in NOT_VACANCY_MARKERS)

def _detect_format(text: str) -> str:
    t = text.lower()
    has_remote = any(m in t for m in REMOTE_MARKERS)
    has_hybrid = any(m in t for m in HYBRID_MARKERS)
    has_office = any(m in t for m in OFFICE_MARKERS)

    if has_remote:
        if has_hybrid or has_office:
            return "🏠 Remote (есть выбор)"
        return "🏠 Remote"
    if has_hybrid:
        return "🏢🏠 Гибрид (без remote)"
    if has_office:
        return "🏢 Офис (без remote)"
    return "❓ не указан"


def _detect_location(text: str) -> str:
    t = text.lower()
    for marker in LOCATION_MARKERS:
        if marker in t:
            return marker.capitalize()
    return ""


def _try_parse_salary(text: str):
    t = text.lower().replace(" ", "")
    eur_match = re.search(r'(\d{3,6})\s*(?:eur|€|евро)', t)
    if eur_match:
        return ("EUR", int(eur_match.group(1)))
    usd_match = re.search(r'(\d{3,6})\s*(?:usd|\$|долл)', t)
    if usd_match:
        return ("USD", int(usd_match.group(1)))
    rub_match = re.search(r'(\d{5,7})\s*(?:rub|руб|₽)', t)
    if rub_match:
        return ("RUB", int(rub_match.group(1)))
    return None


def _vacancy_hash(text: str) -> str:
    return hashlib.md5(text[:300].encode()).hexdigest()


_LINK_RE = re.compile(r'https?://\S+|t\.me/\S+|@\w+', re.IGNORECASE)


def _is_channel_or_link_line(line: str, channel_name: str) -> bool:
    """Строка — ссылка/упоминание или просто название канала (с точностью
    до эмодзи/пунктуации), а не заголовок вакансии."""
    stripped = _LINK_RE.sub('', line).strip(" -—–•*#.,:;|")
    if not stripped:
        return True
    norm = re.sub(r'[^\w\s]', '', line, flags=re.UNICODE).strip().lower()
    chan_norm = re.sub(r'[^\w\s]', '', channel_name, flags=re.UNICODE).strip().lower()
    if chan_norm and norm == chan_norm:
        return True
    return False


def _extract_title(text: str, channel_name: str) -> str:
    """Первая содержательная строка поста; если первая строка — это
    название канала или голая ссылка, берём следующую."""
    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if line and not _is_channel_or_link_line(line, channel_name):
            return line[:80]
    first = text.strip().split("\n")[0] if text.strip() else ""
    return first[:80]


def _build_excerpt(text: str, min_len: int = 300, max_len: int = 400) -> str:
    """Выдержка 300-400 символов без ссылок и лишних переводов строк."""
    t = re.sub(r'https?://\S+|t\.me/\S+', '', text)
    joined = re.sub(r'\s+', ' ', t).strip()
    if len(joined) <= max_len:
        return joined
    cut = joined.rfind(' ', min_len, max_len)
    if cut == -1:
        cut = max_len
    return joined[:cut].rstrip() + "…"


def _extract_contact(text: str, channel: str = "") -> str | None:
    SKIP = {
        'gmail', 'mail', 'yandex', 'google', 'telegram', 'join',
        'channel', 'bot', 'ru', 'com', 'me', 'io', 'co', 'su',
        'hh', 'linkedin', 'tg', 'superjob', 'headhunter', 'career',
    }
    channel_names = {c.lower() for c in CHANNELS_TO_MONITOR}
    channel_names.add(channel.lower())

    for pattern in (
        r'(?:откликат|пишит|контакт|связ[ьи]|hr|резюме|отправл)[^\n@]{0,50}@([a-zA-Z0-9_]{4,32})',
        r'(?:напиш|пиш|пишит)[^\n@]{0,30}@([a-zA-Z0-9_]{4,32})',
    ):
        for m in re.findall(pattern, text.lower()):
            if m not in SKIP and m not in channel_names:
                return m

    for m in re.findall(r'@([a-zA-Z0-9_]{4,32})', text):
        if m.lower() not in SKIP and m.lower() not in channel_names:
            return m

    return None


def _evaluate_vacancy_sync(vacancy_text: str) -> dict | None:
    prompt = f"""Оцени вакансию и напиши сопроводительное письмо для кандидата.

ПРОФИЛЬ КАНДИДАТА:
{CANDIDATE_PROFILE}

ТЕКСТ ВАКАНСИИ:
{vacancy_text[:3000]}

Ответь строго валидным JSON (без markdown-обёртки):
{{
  "is_vacancy": true,
  "fit": "good",
  "fit_note": "одна строка — почему good/stretch/stop",
  "vacancy_title": "Роль — Компания",
  "salary": "зарплата из текста или null",
  "cover_letter": "письмо 4-8 предложений на русском"
}}

Правила:
is_vacancy=false если: это резюме другого человека, пост о поиске работы
(#opentowork, "ищу работу", "рассмотрю предложения"), агрегатор без конкретной
вакансии, новость или статья.
fit="good" — требования покрываются опытом напрямую.
fit="stretch" — конкретный пробел (домен/язык/лет), но смежный опыт есть;
назови пробел в fit_note И в первом предложении письма.
fit="stop" — жёсткий ценз (медицина, госсектор с допуском, обязательный
сертификат, строго офис без удалёнки, требование присутствия в конкретном городе).
Если fit="stop" или is_vacancy=false → cover_letter=null.
Письмо начинается с "Здравствуйте!" на отдельной строке. Далее только факты
из профиля, конкретные цифры, никаких "рад возможности" и "уверен что смогу".
4-8 предложений."""

    try:
        import anthropic
        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
        resp = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=800,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = resp.content[0].text.strip()
        if raw.startswith("```"):
            raw = re.sub(r'^```\w*\n?', '', raw)
            raw = re.sub(r'\n?```$', '', raw)
        m = re.search(r'\{.*\}', raw, re.DOTALL)
        if m:
            raw = m.group(0)
        return json.loads(raw)
    except Exception as exc:
        log.error("evaluate error: %s", exc)
        return None


_PENDING_FILE = Path("/app/memory/pending_jobs.json")

def _load_pending() -> dict:
    try:
        if _PENDING_FILE.exists():
            return json.loads(_PENDING_FILE.read_text())
    except Exception:
        pass
    return {}

def _save_pending(pending: dict) -> None:
    try:
        _PENDING_FILE.write_text(json.dumps(pending, ensure_ascii=False))
    except Exception:
        pass

_pending: dict = _load_pending()


async def _dismiss_card(query, action, context=None):
    try:
        await query.message.delete()
        return
    except Exception:
        pass
    orig = (query.message.text or query.message.caption or "").strip()
    removed = False
    userbot = context.bot_data.get("userbot") if context else None
    if userbot:
        try:
            ent = await userbot.get_input_entity(context.bot.id)
            marks = ("\u0421\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u043e: ", "\u041f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u0435\u043d\u043e: ")
            ids = []
            async for m in userbot.iter_messages(ent, limit=500):
                t = (m.message or "").strip()
                if not t:
                    continue
                if t.startswith(marks):
                    ids.append(m.id)
                elif orig and t[:80] == orig[:80]:
                    ids.append(m.id)
                    removed = True
            if ids:
                await userbot.delete_messages(ent, ids, revoke=True)
        except Exception as exc:
            log.warning("userbot cleanup failed: %s", exc)
    if removed:
        return
    label = "\u0421\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u043e" if action == "save" else "\u041f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u0435\u043d\u043e"
    try:
        title = orig.split("\n")[0][:100]
        await query.message.edit_text(label + ": " + title)
    except Exception:
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass


async def handle_job_callback(update, context) -> bool:
    """Две кнопки на карточке:
    'Понятно' — удаляет карточку из чата, ничего не сохраняя.
    'Сохранить' — пересылает текст вакансии в Saved Messages (через
    юзербот) и убирает карточку из общего потока."""
    query = update.callback_query
    if not query or not (query.data or "").startswith("job:"):
        return False

    try:
        await query.answer()
        _, action, uid = query.data.split(":", 2)
        pending = _pending.pop(uid, None)
        _save_pending(_pending)

        if action == "save" and pending:
            userbot = context.bot_data.get("userbot")
            save_text = (
                f"💾 {pending['vacancy_title']}\n"
                f"Канал: {pending['channel']}\n"
                f"Ссылка: {pending['source_url']}\n"
            )
            if pending.get("contact_ref"):
                save_text += f"Контакт: {pending['contact_ref']}\n"
            save_text += f"\n{pending.get('full_text', '')}"
            if userbot:
                await userbot.send_message("me", save_text)

        if pending and pending.get("contact_ref"):
            from memory.knowledge_base import mark_contact_sent
            status = "saved" if action == "save" else "skipped"
            mark_contact_sent(pending["contact_ref"], pending["vacancy_hash"],
                              pending["vacancy_title"], pending["channel"],
                              status=status)

        await _dismiss_card(query, action, context)
        return True
    except Exception as exc:
        log.error("handle_job_callback failed: %s", exc)
        await _dismiss_card(query, None, context)
        return True

_dialogs_loaded = False
_dialogs_lock = asyncio.Lock()
_dialog_entities: dict = {}  # username.lower() / channel id -> entity


async def _ensure_dialogs(userbot) -> None:
    """Один раз за процесс грузим диалоги: username и access_hash всех каналов,
    где аккаунт состоит, попадают в кэш сессии — без ResolveUsername (он
    жёстко лимитирован, при превышении FloodWait на часы)."""
    global _dialogs_loaded
    from telethon.errors import FloodWaitError
    async with _dialogs_lock:
        if _dialogs_loaded:
            return
        while True:
            try:
                dialogs = await userbot.get_dialogs()
                break
            except FloodWaitError as err:
                log.warning("FloodWait %ss on get_dialogs", err.seconds)
                await asyncio.sleep(err.seconds + 1)
        for d in dialogs:
            e = d.entity
            _dialog_entities[e.id] = e
            names = [getattr(e, "username", None)]
            names += [u.username for u in (getattr(e, "usernames", None) or [])]
            for n in filter(None, names):
                _dialog_entities[n.lower()] = e
        _dialogs_loaded = True
        log.info("dialogs loaded: %d", len(dialogs))


async def resolve_channel(userbot, channel, network: bool = True):
    """Публичный канал — по username, приватный — по числовому id через
    PeerChannel. Сначала кэш сессии; network=False — только кэш, без
    ResolveUsername. При FloodWait ждём указанное время и пробуем ещё раз."""
    from telethon.errors import FloodWaitError
    from telethon.tl.types import PeerChannel

    await _ensure_dialogs(userbot)
    key = channel if isinstance(channel, int) else channel.lower()
    if key in _dialog_entities:
        return _dialog_entities[key]
    peer = PeerChannel(channel) if isinstance(channel, int) else channel
    for attempt in range(3):
        try:
            if network:
                input_peer = await userbot.get_input_entity(peer)
            else:
                input_peer = userbot.session.get_input_entity(peer)
            return await userbot.get_entity(input_peer)
        except FloodWaitError as err:
            log.warning("FloodWait %ss on %r", err.seconds, channel)
            await asyncio.sleep(err.seconds + 1)
    raise RuntimeError(f"FloodWait retries exhausted for {channel!r}")


def channel_label(channel, entity) -> str:
    if isinstance(channel, str):
        return channel
    return getattr(entity, "username", None) or f"c/{channel}"


async def check_channels(userbot) -> dict:
    """Резолвит все каналы с паузой (только из кэша сессии, без
    ResolveUsername), возвращает сводку: ok / dup / failed."""
    ok, dup, failed, seen = [], [], [], {}
    for channel in ALL_CHANNELS:
        try:
            entity = await resolve_channel(userbot, channel, network=False)
        except Exception as exc:
            failed.append((channel, str(exc)[:80]))
        else:
            if entity.id in seen or entity.id in EXCLUDED_CHANNEL_IDS:
                dup.append((channel, seen.get(entity.id, "excluded")))
            else:
                seen[entity.id] = channel
                ok.append(channel)
        await asyncio.sleep(RESOLVE_PAUSE_SEC)
    return {"total": len(ALL_CHANNELS), "ok": ok, "dup": dup, "failed": failed}


async def check_channels_job(context) -> None:
    userbot = context.bot_data.get("userbot")
    if not userbot:
        return
    r = await check_channels(userbot)
    log.info(
        "channels_check: total=%d ok=%d dup=%d failed=%d",
        r["total"], len(r["ok"]), len(r["dup"]), len(r["failed"]),
    )
    for ch, other in r["dup"]:
        log.info("channels_check: dup %r = %r", ch, other)
    for ch, err in r["failed"]:
        log.warning("channels_check: failed %r: %s", ch, err)


async def job_hunter_job(context, force: bool = False) -> None:
    if not force:
        local_hour = (datetime.now(timezone.utc) + timedelta(hours=3)).hour
        if not (9 <= local_hour < 21):
            return

    owner_chat_id = context.bot_data.get("owner_chat_id")
    userbot = context.bot_data.get("userbot")
    if not owner_chat_id or not userbot:
        return

    from memory.knowledge_base import (
        is_job_msg_processed, mark_job_msg_seen, is_contact_processed,
    )
    from telethon.tl.functions.channels import JoinChannelRequest

    from telethon.errors import FloodWaitError

    found = skipped = 0
    seen_ids = set()

    for channel_key in ALL_CHANNELS:
        await asyncio.sleep(RESOLVE_PAUSE_SEC)
        try:
            entity = await resolve_channel(userbot, channel_key)
        except Exception as exc:
            if isinstance(channel_key, int):
                log.warning("can't resolve private %r: %s", channel_key, exc)
                continue
            try:
                await userbot(JoinChannelRequest(channel_key))
                entity = await resolve_channel(userbot, channel_key)
            except Exception as exc:
                log.debug("can't join %r: %s", channel_key, exc)
                continue

        if entity.id in seen_ids or entity.id in EXCLUDED_CHANNEL_IDS:
            continue
        seen_ids.add(entity.id)
        channel = channel_label(channel_key, entity)

        if isinstance(channel_key, str) and getattr(entity, "left", False):
            try:
                await userbot(JoinChannelRequest(entity))
            except FloodWaitError as err:
                log.warning("FloodWait %ss on join %r", err.seconds, channel)
                await asyncio.sleep(err.seconds + 1)
            except Exception:
                pass

        cutoff = datetime.now(timezone.utc) - timedelta(days=14)

        try:
            async for msg in userbot.iter_messages(entity, limit=50):
                if not msg.text or len(msg.text) < 80:
                    continue

                msg_key = f"{channel}:{msg.id}"
                if is_job_msg_processed(msg_key):
                    break
                if msg.date < cutoff:
                    mark_job_msg_seen(msg_key, channel)
                    break
                mark_job_msg_seen(msg_key, channel)

                if not _has_keywords(msg.text):
                    continue
                if _looks_like_resume(msg.text):
                    continue
                if _is_not_vacancy(msg.text):
                    continue
                work_format = _detect_format(msg.text)
                if work_format in ("🏢🏠 Гибрид (без remote)", "🏢 Офис (без remote)"):
                    skipped += 1
                    continue

                salary_info = _try_parse_salary(msg.text)
                if salary_info is not None:
                    currency, val = salary_info
                    if currency == "EUR" and val < SALARY_MIN_EUR:
                        skipped += 1
                        continue
                    if currency == "USD" and val < SALARY_MIN_USD:
                        skipped += 1
                        continue
                    if currency == "RUB" and val < SALARY_MIN_RUB:
                        skipped += 1
                        continue

                contact_ref = _extract_contact(msg.text, channel)

                v_hash = _vacancy_hash(msg.text)
                if contact_ref and is_contact_processed(contact_ref, v_hash):
                    continue

                uid = uuid.uuid4().hex[:8]
                msg_url = (
                    f"https://t.me/{channel}/{msg.id}" if not channel.startswith("c/")
                    else f"https://t.me/c/{entity.id}/{msg.id}"
                )
                post_date = (msg.date + timedelta(hours=3)).strftime("%d.%m.%Y %H:%M")
                location = _detect_location(msg.text)
                channel_name = (
                    f"@{channel}" if not channel.startswith("c/")
                    else (getattr(entity, "title", "") or channel)
                )
                title_guess = _extract_title(msg.text, channel_name)

                _pending[uid] = {
                    "contact_ref":   f"@{contact_ref.lstrip('@')}" if contact_ref else None,
                    "vacancy_hash":  v_hash,
                    "vacancy_title": title_guess,
                    "channel":       channel,
                    "full_text":     msg.text,
                    "source_url":    msg_url,
                }
                _save_pending(_pending)

                esc = html_module.escape
                is_senior = any(m in title_guess.lower() for m in SENIOR_TITLE_MARKERS)
                title_icon = "⭐" if is_senior else "🔹"

                info_line = f"📅 {post_date} · {work_format}"
                if location:
                    info_line += f" · {esc(location)}"

                card_lines = [
                    f"{title_icon} <b>{esc(title_guess)}</b>",
                    info_line,
                ]
                if salary_info is not None:
                    s_currency, s_val = salary_info
                    card_lines.append(f"💰 {s_val} {s_currency}")
                card_lines.append(f"📣 {esc(channel_name)}")
                if contact_ref:
                    card_lines.append(f"✉️ Контакт: @{esc(contact_ref.lstrip('@'))}")

                excerpt = _build_excerpt(msg.text)
                card_lines.append("")
                card_lines.append(f"<blockquote expandable>{esc(excerpt)}</blockquote>")
                text = "\n".join(card_lines)

                kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔗 Открыть пост", url=msg_url)],
                    [
                        InlineKeyboardButton("💾 Сохранить", callback_data=f"job:save:{uid}"),
                        InlineKeyboardButton("👌 Понятно", callback_data=f"job:seen:{uid}"),
                    ],
                ])

                await context.bot.send_message(
                    chat_id=owner_chat_id, text=text, parse_mode="HTML",
                    reply_markup=kb, disable_web_page_preview=True,
                )
                found += 1

        except FloodWaitError as err:
            log.warning("FloodWait %ss on iter_messages %r", err.seconds, channel)
            await asyncio.sleep(err.seconds + 1)
        except Exception as exc:
            log.warning("iter_messages %r failed: %s", channel, exc)

    log.info("job_hunter: found %d, skipped %d", found, skipped)
