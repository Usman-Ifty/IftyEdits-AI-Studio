-- Daily production queue and persisted app settings.
-- One row per proposed Short. (video_id, candidate_key) is unique, so the same suggestion is
-- never proposed twice, even across days or after a restart.
CREATE TABLE daily_queue (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_date     TEXT NOT NULL,
    video_id      INTEGER NOT NULL REFERENCES videos (id),
    candidate_key TEXT NOT NULL,
    project_id    INTEGER REFERENCES short_projects (id),
    render_id     INTEGER REFERENCES short_renders (id),
    title         TEXT NOT NULL DEFAULT '',
    score         REAL NOT NULL DEFAULT 0,
    why           TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'proposed'
                  CHECK (status IN ('proposed', 'ready', 'approved', 'rejected', 'failed')),
    attempts      INTEGER NOT NULL DEFAULT 0,
    error         TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    decided_at    TEXT
);

CREATE UNIQUE INDEX daily_queue_candidate ON daily_queue (video_id, candidate_key);
CREATE INDEX daily_queue_date ON daily_queue (plan_date, status);

CREATE TABLE app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
