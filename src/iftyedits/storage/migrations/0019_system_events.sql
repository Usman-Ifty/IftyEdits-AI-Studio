-- A persistent log of background problems, so errors stay visible after a toast has gone.
CREATE TABLE system_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    source     TEXT NOT NULL,
    level      TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error')),
    message    TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX system_events_recent ON system_events (id DESC);
