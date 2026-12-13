-- Channel-wide analytics and topic research: each row is what one refresh fetched. Additive.
CREATE TABLE channel_reports (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    fetched_at TEXT    NOT NULL,
    channel_id TEXT    NOT NULL,
    payload    TEXT    NOT NULL
);

CREATE TABLE research_runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    fetched_at TEXT    NOT NULL,
    words      TEXT    NOT NULL,
    payload    TEXT    NOT NULL
);
