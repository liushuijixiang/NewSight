-- NewSight local store. Everything here lives on the user's machine.
-- No zhihu cookies, passwords or OAuth tokens are ever written to this file.

PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS read_answers (
    answer_id        TEXT PRIMARY KEY,
    question_id      TEXT NOT NULL,
    question_title   TEXT,
    author           TEXT,
    author_url       TEXT,
    first_read_at    INTEGER NOT NULL,   -- unix seconds, first time the user read it
    last_read_at     INTEGER NOT NULL,   -- unix seconds, most recent read
    read_count       INTEGER NOT NULL DEFAULT 1,
    content_sha256   TEXT NOT NULL,      -- fingerprint of NORMALISED body
    raw_sha256       TEXT,               -- fingerprint of raw payload (diagnostic)
    simhash          TEXT,
    char_len         INTEGER,
    token_count      INTEGER,
    url_count        INTEGER,
    number_count     INTEGER,
    summary          TEXT,               -- short excerpt kept for the "已读" view
    normalized_body  TEXT,               -- normalised text, needed for diffing
    last_checked_at  INTEGER,            -- last time we verified it upstream
    update_state     TEXT NOT NULL DEFAULT 'read',  -- read | resurfaced
    last_change_kind TEXT,               -- none | cosmetic | substantive
    last_change_ratio REAL,
    last_change_reason TEXT,
    hidden           INTEGER NOT NULL DEFAULT 1,  -- 1 = folded in the feed
    manually_restored INTEGER NOT NULL DEFAULT 0,
    source           TEXT NOT NULL DEFAULT 'extension'
);
CREATE INDEX IF NOT EXISTS idx_read_question ON read_answers(question_id);

CREATE TABLE IF NOT EXISTS answer_snapshots (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    answer_id     TEXT NOT NULL,
    checked_at    INTEGER NOT NULL,
    content_sha256 TEXT NOT NULL,
    change_kind   TEXT NOT NULL,
    similarity    REAL,
    char_delta    INTEGER,
    reason        TEXT
);
CREATE INDEX IF NOT EXISTS idx_snap_answer ON answer_snapshots(answer_id);

CREATE TABLE IF NOT EXISTS topics (
    topic_id             TEXT PRIMARY KEY,   -- zhihu question id, or ext:<slug>
    title                TEXT NOT NULL,
    url                  TEXT,
    origin               TEXT NOT NULL,      -- hot_list | radar | search | extension
    state                TEXT NOT NULL,      -- NEW|ACTIVE|STALE|EXHAUSTED|REACTIVATED
    score                REAL NOT NULL DEFAULT 0,
    first_seen_at        INTEGER NOT NULL,
    last_seen_at         INTEGER NOT NULL,
    last_valid_update_at INTEGER,            -- last time a quality new answer appeared
    valid_new_answers    INTEGER NOT NULL DEFAULT 0,
    known_answers        INTEGER NOT NULL DEFAULT 0,
    read_answers_count   INTEGER NOT NULL DEFAULT 0,
    high_quality_count   INTEGER NOT NULL DEFAULT 0,
    read_coverage        REAL NOT NULL DEFAULT 0,
    avg_quality          REAL NOT NULL DEFAULT 0,
    external_heat        REAL NOT NULL DEFAULT 0,
    muted                INTEGER NOT NULL DEFAULT 0,
    manually_restored    INTEGER NOT NULL DEFAULT 0,
    last_reason          TEXT
);

CREATE TABLE IF NOT EXISTS topic_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id   TEXT NOT NULL,
    at         INTEGER NOT NULL,
    from_state TEXT,
    to_state   TEXT,
    kind       TEXT NOT NULL,   -- transition | external_event | new_answer | read
    detail     TEXT
);
CREATE INDEX IF NOT EXISTS idx_event_topic ON topic_events(topic_id);

CREATE TABLE IF NOT EXISTS external_events (
    event_id       TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    category       TEXT NOT NULL,
    source_name    TEXT,
    source_url     TEXT,
    published_at   INTEGER,
    discovered_at  INTEGER NOT NULL,
    importance     REAL NOT NULL DEFAULT 0,
    simhash        TEXT,
    corroborations INTEGER NOT NULL DEFAULT 1,
    zhihu_covered  INTEGER NOT NULL DEFAULT 0,   -- present on official hot list?
    linked_topic   TEXT,
    best_quality   REAL,
    injected       INTEGER NOT NULL DEFAULT 0,
    decision       TEXT,
    data_source    TEXT NOT NULL DEFAULT 'live'  -- live | cache | fixture
);

CREATE TABLE IF NOT EXISTS answers_seen (
    answer_id     TEXT PRIMARY KEY,
    question_id   TEXT,
    topic_id      TEXT,
    author        TEXT,
    title         TEXT,
    url           TEXT,
    excerpt       TEXT,
    vote_count    INTEGER,
    comment_count INTEGER,
    created_at    INTEGER,
    edited_at     INTEGER,
    authority     TEXT,
    quality       REAL,
    quality_grade TEXT,
    quality_detail TEXT,
    first_seen_at INTEGER NOT NULL,
    data_source   TEXT NOT NULL DEFAULT 'live'
);
CREATE INDEX IF NOT EXISTS idx_seen_topic ON answers_seen(topic_id);

CREATE TABLE IF NOT EXISTS api_cache (
    cache_key  TEXT PRIMARY KEY,
    endpoint   TEXT NOT NULL,
    payload    TEXT NOT NULL,
    fetched_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS api_calls (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         INTEGER NOT NULL,
    endpoint   TEXT NOT NULL,
    status     TEXT NOT NULL,   -- live | cache | error | budget_exhausted | no_credentials
    http_code  INTEGER,
    api_code   INTEGER,
    message    TEXT,
    latency_ms INTEGER
);
CREATE INDEX IF NOT EXISTS idx_calls_at ON api_calls(at);
