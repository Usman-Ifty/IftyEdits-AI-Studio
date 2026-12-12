-- 14-day growth experiment log. One row per Short published during the experiment.
-- Numbers copied from YouTube Studio are nullable: NULL means "not recorded", never zero.
CREATE TABLE experiment_entries (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    upload_date         TEXT NOT NULL,
    video_id            TEXT NOT NULL,
    topic               TEXT NOT NULL DEFAULT '',
    hook_type           TEXT NOT NULL DEFAULT '',
    language            TEXT NOT NULL DEFAULT '',
    duration_s          REAL,
    shown_in_feed       INTEGER,
    views               INTEGER,
    viewed_percent      REAL,
    avg_view_seconds    REAL,
    avg_percent_viewed  REAL,
    traffic_sources     TEXT NOT NULL DEFAULT '',
    notes               TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE UNIQUE INDEX experiment_entries_video ON experiment_entries (video_id);
