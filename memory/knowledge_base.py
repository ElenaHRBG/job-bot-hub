import sqlite3
from pathlib import Path

DB_PATH = Path("/app/memory/jobbot.db")


def _get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    schema_path = Path("/app/memory/schema.sql")
    conn = _get_conn()
    with open(schema_path, "r") as f:
        conn.executescript(f.read())
    conn.commit()
    conn.close()


def is_job_msg_processed(msg_key: str) -> bool:
    conn = _get_conn()
    row = conn.execute(
        "SELECT 1 FROM job_msgs WHERE msg_key = ?", (msg_key,)
    ).fetchone()
    conn.close()
    return row is not None


def mark_job_msg_seen(msg_key: str, channel: str) -> None:
    conn = _get_conn()
    conn.execute(
        "INSERT OR IGNORE INTO job_msgs (msg_key, channel) VALUES (?, ?)",
        (msg_key, channel),
    )
    conn.commit()
    conn.close()


def is_contact_processed(contact_ref: str, vacancy_hash: str) -> bool:
    conn = _get_conn()
    row = conn.execute(
        "SELECT 1 FROM job_contacts WHERE contact_ref = ? AND vacancy_hash = ?",
        (contact_ref, vacancy_hash),
    ).fetchone()
    conn.close()
    return row is not None


def mark_contact_sent(contact_ref: str, vacancy_hash: str, vacancy_title: str,
                       channel: str, status: str = "sent") -> None:
    conn = _get_conn()
    conn.execute(
        """INSERT OR IGNORE INTO job_contacts
           (contact_ref, vacancy_hash, vacancy_title, channel, status)
           VALUES (?, ?, ?, ?, ?)""",
        (contact_ref, vacancy_hash, vacancy_title, channel, status),
    )
    conn.commit()
    conn.close()


def get_setting(key: str) -> str | None:
    conn = _get_conn()
    row = conn.execute(
        "SELECT value FROM bot_settings WHERE key = ?", (key,)
    ).fetchone()
    conn.close()
    return row[0] if row else None


def set_setting(key: str, value: str) -> None:
    conn = _get_conn()
    conn.execute(
        "INSERT INTO bot_settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()
    conn.close()


def is_search_forwarded(chat_id: int, msg_id: int) -> bool:
    conn = _get_conn()
    row = conn.execute(
        "SELECT 1 FROM search_forwards WHERE chat_id = ? AND msg_id = ?",
        (chat_id, msg_id),
    ).fetchone()
    conn.close()
    return row is not None


def mark_search_forwarded(chat_id: int, msg_id: int, query: str) -> None:
    conn = _get_conn()
    conn.execute(
        "INSERT OR IGNORE INTO search_forwards (chat_id, msg_id, query) VALUES (?, ?, ?)",
        (chat_id, msg_id, query),
    )
    conn.commit()
    conn.close()
