CREATE TABLE IF NOT EXISTS job_msgs (
    msg_key    TEXT PRIMARY KEY,
    channel    TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS job_contacts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_ref   TEXT NOT NULL,
    vacancy_hash  TEXT NOT NULL,
    vacancy_title TEXT,
    channel       TEXT,
    status        TEXT DEFAULT 'sent',
    created_at    TEXT DEFAULT (datetime('now')),
    UNIQUE(contact_ref, vacancy_hash)
);

CREATE TABLE IF NOT EXISTS bot_settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS search_forwards (
    chat_id    INTEGER NOT NULL,
    msg_id     INTEGER NOT NULL,
    query      TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (chat_id, msg_id)
);
