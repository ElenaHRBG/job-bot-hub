# job-bot-telegram: a Telegram bot that watches job channels and sends one card per vacancy

A personal job-search helper. A Telegram userbot (Telethon) reads public job channels, a regular bot (python-telegram-bot) sends you a card for every relevant vacancy, and you decide what to do with it.

- Filters by role keywords in the first 500 characters of a post (so digest posts with one role buried in the middle do not pass).
- Drops job-seeker posts and "not a vacancy" posts (webinars, market reviews, agency ads) using editable marker lists.
- Detects work format (remote / hybrid / office), salary and a contact when they are in the text.
- Card buttons: **Open post**, **Save** (copies the vacancy to your own Saved Messages), **Got it** (removes the card).
- Runs twice a day by default (11:00 and 19:00 Europe/Sofia, change in `bot/main.py`). `/runjobs` runs it on demand.
- Extra commands: `/stats` and `/allstats` (export your chats with subscriber counts), `/find` (search across your chats), `/cancel`.
- Optional: on-demand fit check and a draft cover letter through the Anthropic API.

**The bot never writes to recruiters on your behalf.** You read the card and write yourself.

## Setup
1. Get your own keys: bot token from @BotFather, `api_id` / `api_hash` from https://my.telegram.org, your chat id from @userinfobot, optionally an Anthropic API key.
2. Copy `.env.example` to `.env` and fill it in.
3. In `config/`, copy each `*.example.txt` to the same name without `.example` and put your own lists there: channels, role keywords, resume markers, not-a-vacancy markers, and (optional) your candidate profile.
4. Log in once locally with Telethon to create the session file `memory/userbot_session.session` (it is the key to your account, never publish it).
5. `docker compose up -d --build`.

## Security and privacy
- Never commit `.env`, `*.session`, `google.json`, databases or your real `config/*.txt` files. The `.gitignore` here excludes them.
- If a log with your bot token was copied anywhere, revoke the token in @BotFather and update `.env`.
- Use only on your own Telegram account and follow Telegram's terms. Do not turn it into a mass-mailing tool.

## Status
Personal project, used by the author. Provided as is, without warranty.

Author: [Elena Shchelchkova](https://www.linkedin.com/in/elenabg)

---

## По-русски
Телеграм-бот для поиска работы: юзербот читает публичные каналы с вакансиями, фильтрует по ключевым словам, отсеивает резюме и посты не про вакансии, а обычный бот присылает по карточке на каждую вакансию с кнопками «Открыть пост», «Сохранить» и «Понятно». Бот никогда не пишет HR от вашего имени.

Свои списки (каналы, слова должностей, маркеры) кладутся в `config/` по образцу `*.example.txt` и не публикуются. Ключи и файл сессии не публикуйте никогда.
