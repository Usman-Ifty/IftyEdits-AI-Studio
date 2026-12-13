-- Saved audio and picture reviews of an export, shared by the Daily and Upload pages.
CREATE TABLE quality_reviews (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    render_id   INTEGER NOT NULL REFERENCES short_renders (id) ON DELETE CASCADE,
    kind        TEXT NOT NULL CHECK (kind IN ('audio', 'picture')),
    ok          INTEGER NOT NULL,
    result_json TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE UNIQUE INDEX quality_reviews_render_kind ON quality_reviews (render_id, kind);
